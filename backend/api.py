"""FastAPI 路由"""
from datetime import date, datetime
from typing import Optional
import json
import logging

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.config import load_config
from backend.storage import get_session, init_db
from backend.storage import repository as repo
from backend.pipeline import run_daily_pipeline
from backend.factors.composite import FACTOR_GROUPS, GROUP_NAMES
from backend.sync import (
    submit_sync, recover_interrupted_tasks, add_schedule,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="A股量化选股系统", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup():
    init_db()
    # 恢复上次进程中断的 running 同步任务
    try:
        recovered = recover_interrupted_tasks()
        if recovered:
            logger.warning("恢复 %d 个中断的同步任务", recovered)
    except Exception as e:
        logger.warning("恢复中断任务失败: %s", e)
    logger.info("数据库已初始化")


@app.get("/api/health")
def health():
    return {"status": "ok", "time": datetime.now().isoformat()}


@app.get("/api/selection/latest")
def get_latest_selection():
    """获取最新一期选股结果"""
    with get_session() as session:
        results = repo.get_latest_selection(session)
        if not results:
            return {"trade_date": None, "count": 0, "results": []}
        return {
            "trade_date": results[0].trade_date.isoformat(),
            "count": len(results),
            "results": [r.to_dict() for r in results],
        }


@app.get("/api/selection/history")
def get_selection_history(
    limit: int = Query(30, ge=1, le=100, description="返回日期数量"),
):
    """获取有选股结果的日期列表"""
    with get_session() as session:
        dates = repo.get_selection_dates(session, limit=limit)
        return {"dates": [d.isoformat() for d in dates]}


@app.get("/api/selection/{trade_date}")
def get_selection_by_date(trade_date: date):
    """获取某日选股结果"""
    with get_session() as session:
        results = repo.get_selection_by_date(session, trade_date)
        if not results:
            raise HTTPException(status_code=404, detail="该日无选股结果")
        return {
            "trade_date": trade_date.isoformat(),
            "count": len(results),
            "results": [r.to_dict() for r in results],
        }


@app.get("/api/quotes/{ts_code}")
def get_quotes(
    ts_code: str,
    days: int = Query(60, ge=1, le=500),
):
    """获取个股近 N 日行情"""
    with get_session() as session:
        quotes = repo.get_daily_quotes(session, ts_code, limit=days)
        return {
            "ts_code": ts_code,
            "count": len(quotes),
            "quotes": [q.to_dict() for q in quotes],
        }


@app.get("/api/factors/{ts_code}")
def get_factor_detail(
    ts_code: str,
    trade_date: Optional[date] = Query(None, description="日期，默认最新"),
):
    """获取个股因子明细（含原始因子值 + 标准化得分）"""
    with get_session() as session:
        if trade_date is None:
            latest_date = repo.get_latest_trade_date(session)
            if latest_date is None:
                raise HTTPException(status_code=404, detail="无行情数据")
            trade_date = latest_date
        factor = repo.get_factor_score(session, ts_code, trade_date)
        if factor is None:
            raise HTTPException(status_code=404, detail="无因子数据")
        result = factor.to_dict()
        raw = factor.raw_factors
        if raw:
            try:
                result["raw_factors"] = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                result["raw_factors"] = raw
        else:
            result["raw_factors"] = None
        return result


@app.post("/api/run")
def trigger_pipeline(trade_date: Optional[date] = None):
    """手动触发每日流水线"""
    result = run_daily_pipeline(trade_date)
    return result


@app.get("/api/config")
def get_factor_config():
    """获取当前因子权重配置"""
    cfg = load_config()
    factor_cfg = cfg["factors"]
    return {
        "group_weights": factor_cfg["weights"],
        "factor_weights": factor_cfg.get("factor_weights", {}),
        "factor_groups": FACTOR_GROUPS,
        "group_names": GROUP_NAMES,
        "selection": factor_cfg["selection"],
        "preprocess": factor_cfg.get("preprocess", {}),
    }


@app.get("/api/analysis/ic")
def analyze_ic(
    start: date = Query(..., description="起始日期 YYYY-MM-DD"),
    end: date = Query(..., description="结束日期 YYYY-MM-DD"),
    holding_days: int = Query(5, ge=1, le=60, description="持有期天数"),
):
    """因子 IC / Rank IC 分析"""
    from backend.analysis import analyze_factors
    results = analyze_factors(start, end, holding_days=holding_days)
    return {"start": start.isoformat(), "end": end.isoformat(), "results": results}


@app.get("/api/analysis/optimize")
def optimize_weights_api(
    start: date = Query(..., description="起始日期 YYYY-MM-DD"),
    end: date = Query(..., description="结束日期 YYYY-MM-DD"),
    method: str = Query("icir", description="优化方法"),
    min_ic: float = Query(0.0, description="最低 IC 阈值"),
):
    """因子权重优化"""
    from backend.analysis import analyze_factors
    from backend.analysis.optimizer import (
        optimize_weights,
        group_weights_from_factor_weights,
        factor_weights_within_groups,
    )
    ic_results = analyze_factors(start, end)
    weights = optimize_weights(ic_results, method=method, min_ic=min_ic)
    group_w = group_weights_from_factor_weights(weights, FACTOR_GROUPS)
    within_groups = factor_weights_within_groups(weights, FACTOR_GROUPS)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "method": method,
        "factor_weights": weights,
        "group_weights": group_w,
        "within_groups": within_groups,
        "ic_results": ic_results,
    }


@app.get("/api/analysis/backtest")
def run_backtest_api(
    start: date = Query(..., description="起始日期 YYYY-MM-DD"),
    end: date = Query(..., description="结束日期 YYYY-MM-DD"),
    top_n: int = Query(100, ge=10, le=500, description="选股数量"),
    rebalance_freq: int = Query(5, ge=1, le=20, description="调仓频率"),
    cost: float = Query(0.001, ge=0, le=0.01, description="单边交易成本"),
):
    """回测"""
    from backend.analysis.backtest import run_backtest
    result = run_backtest(
        start_date=start,
        end_date=end,
        top_n=top_n,
        rebalance_freq=rebalance_freq,
        transaction_cost=cost,
    )
    return result.to_dict()


# ==================== 个股行情同步 ====================

class SyncRequest(BaseModel):
    """同步任务请求"""
    ts_code: str
    start_date: date
    end_date: date
    source: Optional[str] = None
    adj: Optional[str] = None


class ScheduleRequest(BaseModel):
    """同步计划请求"""
    ts_code: str
    start_date: date
    end_date: Optional[date] = None
    frequency: str = "daily"   # once / daily / weekly
    source: Optional[str] = None
    adj: Optional[str] = None


@app.post("/api/sync")
def sync_stock(req: SyncRequest):
    """提交个股行情同步任务（异步，立即返回 task_id）"""
    task_id = submit_sync(
        req.ts_code, req.start_date, req.end_date,
        data_source=req.source, adj=req.adj,
    )
    return {"task_id": task_id, "status": "pending"}


@app.get("/api/sync/status/{task_id}")
def sync_status(task_id: str):
    """查询同步任务状态"""
    with get_session() as session:
        t = repo.get_sync_task(session, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        result = t.to_dict()
        # 解析 validation_details JSON 便于前端展示
        if result.get("validation_details"):
            try:
                result["validation_details"] = json.loads(result["validation_details"])
            except (json.JSONDecodeError, TypeError):
                pass
        return result


@app.get("/api/sync/tasks")
def sync_tasks(
    status: Optional[str] = Query(None, description="按状态过滤"),
    ts_code: Optional[str] = Query(None, description="按股票代码过滤"),
    limit: int = Query(100, ge=1, le=500),
):
    """列出同步任务"""
    with get_session() as session:
        tasks = repo.list_sync_tasks(
            session, status=status, ts_code=ts_code, limit=limit
        )
        return {"count": len(tasks), "tasks": [t.to_dict() for t in tasks]}


@app.post("/api/sync/cancel/{task_id}")
def cancel_sync(task_id: str):
    """取消同步任务（在下一个分片前生效）"""
    with get_session() as session:
        t = repo.update_sync_task(session, task_id, status="cancelled")
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
    return {"task_id": task_id, "status": "cancelled"}


@app.post("/api/sync/schedules")
def create_schedule(req: ScheduleRequest):
    """创建同步计划"""
    sid = add_schedule(
        req.ts_code, req.start_date, req.end_date, req.frequency,
        data_source=req.source, adj=req.adj,
    )
    return {"schedule_id": sid, "status": "created"}


@app.get("/api/sync/schedules")
def list_schedules(enabled_only: bool = Query(False)):
    """列出同步计划"""
    with get_session() as session:
        scheds = repo.list_sync_schedules(session, enabled_only=enabled_only)
        return {"count": len(scheds), "schedules": [s.to_dict() for s in scheds]}


@app.delete("/api/sync/schedules/{schedule_id}")
def delete_schedule(schedule_id: int):
    """删除同步计划"""
    with get_session() as session:
        ok = repo.delete_sync_schedule(session, schedule_id)
        if not ok:
            raise HTTPException(status_code=404, detail="计划不存在")
    return {"schedule_id": schedule_id, "deleted": True}
