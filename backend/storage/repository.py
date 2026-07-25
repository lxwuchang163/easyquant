"""数据仓储层：CRUD 操作"""
from datetime import date, datetime, timedelta
from typing import Iterable
import json

from sqlalchemy import select, func, delete, and_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from backend.storage.models import (
    StockBasic, DailyQuote, FactorScore, SelectionResult,
    SyncSchedule, SyncTask, FinancialData,
)


# ---------- 股票基本信息 ----------

_BATCH_SIZE = 500

def upsert_stocks(session: Session, stocks: list[dict]) -> int:
    """批量 upsert 股票基本信息（返回写入条数）"""
    if not stocks:
        return 0
    total = 0
    for i in range(0, len(stocks), _BATCH_SIZE):
        batch = stocks[i:i + _BATCH_SIZE]
        stmt = sqlite_insert(StockBasic).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code"],
            set_={
                "name": stmt.excluded.name,
                "industry": stmt.excluded.industry,
                "list_date": stmt.excluded.list_date,
                "is_st": stmt.excluded.is_st,
            },
        )
        session.execute(stmt)
        total += len(batch)
    return total


def get_all_stocks(session: Session) -> list[StockBasic]:
    return list(session.scalars(select(StockBasic)))


def get_stock(session: Session, ts_code: str) -> StockBasic | None:
    return session.scalar(select(StockBasic).where(StockBasic.ts_code == ts_code))


# ---------- 日线行情 ----------

def upsert_daily_quotes(session: Session, quotes: list[dict]) -> int:
    """批量 upsert 日线行情"""
    if not quotes:
        return 0
    total = 0
    for i in range(0, len(quotes), _BATCH_SIZE):
        batch = quotes[i:i + _BATCH_SIZE]
        stmt = sqlite_insert(DailyQuote).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code", "trade_date"],
            set_={
                "open": stmt.excluded.open,
                "high": stmt.excluded.high,
                "low": stmt.excluded.low,
                "close": stmt.excluded.close,
                "vol": stmt.excluded.vol,
                "amount": stmt.excluded.amount,
                "pct_chg": stmt.excluded.pct_chg,
                "pre_close": stmt.excluded.pre_close,
            },
        )
        session.execute(stmt)
        total += len(batch)
    return total


def get_latest_trade_date(session: Session) -> date | None:
    """获取数据库中最新交易日"""
    return session.scalar(select(func.max(DailyQuote.trade_date)))


def get_daily_quotes(
    session: Session,
    ts_code: str,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int | None = None,
) -> list[DailyQuote]:
    """获取个股日线行情，按日期升序"""
    stmt = select(DailyQuote).where(DailyQuote.ts_code == ts_code)
    if start_date:
        stmt = stmt.where(DailyQuote.trade_date >= start_date)
    if end_date:
        stmt = stmt.where(DailyQuote.trade_date <= end_date)
    stmt = stmt.order_by(DailyQuote.trade_date.asc())
    if limit:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def get_latest_quotes_for_all(session: Session, trade_date: date) -> list[DailyQuote]:
    """获取某日全部股票行情"""
    stmt = select(DailyQuote).where(DailyQuote.trade_date == trade_date)
    return list(session.scalars(stmt))


# ---------- 因子得分 ----------

def upsert_factor_scores(session: Session, scores: list[dict]) -> int:
    if not scores:
        return 0
    total = 0
    for i in range(0, len(scores), _BATCH_SIZE):
        batch = scores[i:i + _BATCH_SIZE]
        stmt = sqlite_insert(FactorScore).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code", "trade_date"],
            set_={c.name: getattr(stmt.excluded, c.name) for c in FactorScore.__table__.columns
                  if c.name not in ("id", "ts_code", "trade_date")},
        )
        session.execute(stmt)
        total += len(batch)
    return total


def get_factor_score(
    session: Session, ts_code: str, trade_date: date
) -> FactorScore | None:
    return session.scalar(
        select(FactorScore).where(
            FactorScore.ts_code == ts_code,
            FactorScore.trade_date == trade_date,
        )
    )


# ---------- 选股结果 ----------

def save_selection_results(session: Session, results: list[dict]) -> int:
    if not results:
        return 0
    # 先删除同日已有结果
    trade_date = results[0]["trade_date"]
    session.execute(
        delete(SelectionResult).where(SelectionResult.trade_date == trade_date)
    )
    session.bulk_save_objects([SelectionResult(**r) for r in results])
    return len(results)


def get_latest_selection(session: Session) -> list[SelectionResult]:
    """获取最新一期选股结果"""
    latest_date = session.scalar(select(func.max(SelectionResult.trade_date)))
    if latest_date is None:
        return []
    stmt = (
        select(SelectionResult)
        .where(SelectionResult.trade_date == latest_date)
        .order_by(SelectionResult.rank.asc())
    )
    return list(session.scalars(stmt))


def get_selection_by_date(
    session: Session, trade_date: date
) -> list[SelectionResult]:
    stmt = (
        select(SelectionResult)
        .where(SelectionResult.trade_date == trade_date)
        .order_by(SelectionResult.rank.asc())
    )
    return list(session.scalars(stmt))


def get_selection_dates(session: Session, limit: int = 30) -> list[date]:
    """获取有选股结果的日期列表（降序）"""
    stmt = (
        select(SelectionResult.trade_date)
        .distinct()
        .order_by(SelectionResult.trade_date.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


# ---------- 同步任务 ----------

def create_sync_task(session: Session, task: dict) -> SyncTask:
    """创建同步任务记录"""
    obj = SyncTask(**task)
    session.add(obj)
    session.flush()
    return obj


def update_sync_task(session: Session, task_id: str, **fields) -> SyncTask | None:
    """按 task_id 更新同步任务字段"""
    obj = session.scalar(select(SyncTask).where(SyncTask.task_id == task_id))
    if obj is None:
        return None
    for k, v in fields.items():
        if hasattr(obj, k):
            setattr(obj, k, v)
    session.flush()
    return obj


def get_sync_task(session: Session, task_id: str) -> SyncTask | None:
    return session.scalar(select(SyncTask).where(SyncTask.task_id == task_id))


def list_sync_tasks(
    session: Session,
    status: str | None = None,
    ts_code: str | None = None,
    limit: int = 100,
) -> list[SyncTask]:
    """列出同步任务（按创建时间降序）"""
    stmt = select(SyncTask)
    if status:
        stmt = stmt.where(SyncTask.status == status)
    if ts_code:
        stmt = stmt.where(SyncTask.ts_code == ts_code)
    stmt = stmt.order_by(SyncTask.created_at.desc()).limit(limit)
    return list(session.scalars(stmt))


def find_active_task_for_stock(
    session: Session, ts_code: str, within_hours: int = 1
) -> SyncTask | None:
    """查找最近 N 小时内 pending/running 的同股票任务（去重用）"""
    cutoff = datetime.utcnow() - timedelta(hours=within_hours)
    stmt = (
        select(SyncTask)
        .where(
            and_(
                SyncTask.ts_code == ts_code,
                SyncTask.status.in_(["pending", "running"]),
                SyncTask.created_at >= cutoff,
            )
        )
        .order_by(SyncTask.created_at.desc())
        .limit(1)
    )
    return session.scalar(stmt)


# ---------- 同步计划 ----------

def create_sync_schedule(session: Session, schedule: dict) -> SyncSchedule:
    obj = SyncSchedule(**schedule)
    session.add(obj)
    session.flush()
    return obj


def get_sync_schedule(session: Session, schedule_id: int) -> SyncSchedule | None:
    return session.scalar(select(SyncSchedule).where(SyncSchedule.id == schedule_id))


def list_sync_schedules(
    session: Session, enabled_only: bool = False
) -> list[SyncSchedule]:
    stmt = select(SyncSchedule)
    if enabled_only:
        stmt = stmt.where(SyncSchedule.enabled == True)  # noqa: E712
    stmt = stmt.order_by(SyncSchedule.id.asc())
    return list(session.scalars(stmt))


def delete_sync_schedule(session: Session, schedule_id: int) -> bool:
    obj = session.scalar(select(SyncSchedule).where(SyncSchedule.id == schedule_id))
    if obj is None:
        return False
    session.delete(obj)
    session.flush()
    return True


def update_sync_schedule(
    session: Session, schedule_id: int, **fields
) -> SyncSchedule | None:
    obj = session.scalar(select(SyncSchedule).where(SyncSchedule.id == schedule_id))
    if obj is None:
        return None
    for k, v in fields.items():
        if hasattr(obj, k):
            setattr(obj, k, v)
    session.flush()
    return obj


def get_due_schedules(session: Session, now: datetime) -> list[SyncSchedule]:
    """获取到期且启用的同步计划：enabled=1 AND next_run_at <= now"""
    stmt = (
        select(SyncSchedule)
        .where(
            and_(
                SyncSchedule.enabled == True,  # noqa: E712
                SyncSchedule.next_run_at <= now,
            )
        )
        .order_by(SyncSchedule.next_run_at.asc())
    )
    return list(session.scalars(stmt))


# ---------- 同步校验查询 ----------

def count_quotes_in_range(
    session: Session, ts_code: str, start: date, end: date
) -> int:
    """统计某股票在日期区间内的行情记录数"""
    stmt = (
        select(func.count(DailyQuote.id))
        .where(
            and_(
                DailyQuote.ts_code == ts_code,
                DailyQuote.trade_date >= start,
                DailyQuote.trade_date <= end,
            )
        )
    )
    return int(session.scalar(stmt) or 0)


def get_quote_dates_in_range(
    session: Session, ts_code: str, start: date, end: date
) -> list[date]:
    """获取某股票在日期区间内的交易日列表（升序）"""
    stmt = (
        select(DailyQuote.trade_date)
        .where(
            and_(
                DailyQuote.ts_code == ts_code,
                DailyQuote.trade_date >= start,
                DailyQuote.trade_date <= end,
            )
        )
        .order_by(DailyQuote.trade_date.asc())
    )
    return list(session.scalars(stmt))


# ---------- 财务数据缓存 ----------

def upsert_financial_data(session: Session, data: dict) -> FinancialData:
    """upsert 单只股票财务数据缓存"""
    ts_code = data["ts_code"]
    stmt = sqlite_insert(FinancialData).values(data)
    stmt = stmt.on_conflict_do_update(
        index_elements=["ts_code"],
        set_={
            "roe": stmt.excluded.roe,
            "gross_profit_margin": stmt.excluded.gross_profit_margin,
            "debt_ratio": stmt.excluded.debt_ratio,
            "ocf_to_np": stmt.excluded.ocf_to_np,
            "net_profit_growth": stmt.excluded.net_profit_growth,
            "report_date": stmt.excluded.report_date,
            "updated_at": datetime.utcnow(),
        },
    )
    session.execute(stmt)
    session.flush()
    return session.scalar(select(FinancialData).where(FinancialData.ts_code == ts_code))


def get_financial_data_cached(
    session: Session, ts_code: str, max_age_days: int = 7
) -> dict | None:
    """获取缓存中的财务数据，超期返回 None

    Returns: dict or None（无缓存或已过期）
    """
    obj = session.scalar(select(FinancialData).where(FinancialData.ts_code == ts_code))
    if obj is None:
        return None
    if obj.updated_at:
        age = datetime.utcnow() - obj.updated_at
        if age.days >= max_age_days:
            return None
    return {
        "roe": obj.roe,
        "gross_profit_margin": obj.gross_profit_margin,
        "debt_ratio": obj.debt_ratio,
        "ocf_to_np": obj.ocf_to_np,
        "net_profit_growth": obj.net_profit_growth,
        "report_date": obj.report_date,
    }


def get_all_financial_cache(session: Session) -> dict[str, dict]:
    """获取全部缓存财务数据（用于因子计算批量读取）

    Returns: { ts_code: { roe, gross_profit_margin, ... } }
    """
    result = {}
    for obj in session.scalars(select(FinancialData)):
        result[obj.ts_code] = {
            "roe": obj.roe,
            "gross_profit_margin": obj.gross_profit_margin,
            "debt_ratio": obj.debt_ratio,
            "ocf_to_np": obj.ocf_to_np,
            "net_profit_growth": obj.net_profit_growth,
            "report_date": obj.report_date,
        }
    return result
