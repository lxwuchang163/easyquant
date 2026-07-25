"""命令行入口

用法：
    python -m backend.cli init-db                    # 初始化数据库
    python -m backend.cli update-stocks              # 更新股票列表
    python -m backend.cli fetch DATE                # 抓取某日行情 YYYYMMDD
    python -m backend.cli factors DATE               # 计算某日因子
    python -m backend.cli select DATE                # 执行选股
    python -m backend.cli run [DATE]                 # 执行完整流水线
    python -m backend.cli init-history DAYS          # 抓取近 N 天历史
    python -m backend.cli analyze START END          # 因子 IC 分析
    python -m backend.cli optimize START END        # 因子权重优化
    python -m backend.cli backtest START END         # 回测
    python -m backend.cli serve                      # 启动 API
    python -m backend.cli schedule                   # 启动定时调度
"""
import argparse
import logging
from datetime import date, datetime, timedelta
import sys

from backend.storage import init_db
from backend.fetcher.data_fetcher import (
    update_stock_basic, update_daily_quotes, init_history, fetch_latest_trade_date
)
from backend.factors.composite import compute_all_factors
from backend.selector.stock_selector import run_selection
from backend.pipeline import run_daily_pipeline


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y%m%d").date()


def main():
    parser = argparse.ArgumentParser(description="A股量化程序 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="初始化数据库表")
    sub.add_parser("reset-db", help="删除并重建数据库（表结构变更后使用）")
    sub.add_parser("update-stocks", help="更新股票基本信息")

    p_fetch = sub.add_parser("fetch", help="抓取某日行情")
    p_fetch.add_argument("date", type=str, help="日期 YYYYMMDD")

    p_factors = sub.add_parser("factors", help="计算某日因子")
    p_factors.add_argument("date", type=str, help="日期 YYYYMMDD")

    p_select = sub.add_parser("select", help="执行选股")
    p_select.add_argument("date", type=str, help="日期 YYYYMMDD")

    p_run = sub.add_parser("run", help="执行完整流水线")
    p_run.add_argument("date", nargs="?", type=str, help="日期 YYYYMMDD（可选，默认最新交易日）")

    p_init_hist = sub.add_parser("init-history", help="抓取近 N 天历史行情")
    p_init_hist.add_argument("days", type=int, help="天数")

    p_fetch_fin = sub.add_parser("fetch-financial", help="批量预抓取财务数据到缓存")
    p_fetch_fin.add_argument("--skip-ocf", action="store_true",
                             help="跳过 ocf_to_np（省 2 次 API/股，速度提升 3 倍）")
    p_fetch_fin.add_argument("--limit", type=int, default=None,
                             help="只抓前 N 只（调试用）")

    p_analyze = sub.add_parser("analyze", help="因子 IC 分析")
    p_analyze.add_argument("start", type=str, help="起始日期 YYYYMMDD")
    p_analyze.add_argument("end", type=str, help="结束日期 YYYYMMDD")
    p_analyze.add_argument("--holding-days", type=int, default=5, help="持有期天数")

    p_optimize = sub.add_parser("optimize", help="因子权重优化")
    p_optimize.add_argument("start", type=str, help="起始日期 YYYYMMDD")
    p_optimize.add_argument("end", type=str, help="结束日期 YYYYMMDD")
    p_optimize.add_argument("--method", type=str, default="icir",
                            choices=["equal", "ic", "icir", "rank_ic", "rank_icir"],
                            help="权重优化方法")
    p_optimize.add_argument("--min-ic", type=float, default=0.0, help="最低 IC 阈值")

    p_backtest = sub.add_parser("backtest", help="回测")
    p_backtest.add_argument("start", type=str, help="起始日期 YYYYMMDD")
    p_backtest.add_argument("end", type=str, help="结束日期 YYYYMMDD")
    p_backtest.add_argument("--top-n", type=int, default=100, help="选股数量")
    p_backtest.add_argument("--rebalance-freq", type=int, default=5, help="调仓频率（每N个因子日）")
    p_backtest.add_argument("--cost", type=float, default=0.001, help="单边交易成本")

    sub.add_parser("serve", help="启动 API 服务")
    sub.add_parser("schedule", help="启动定时调度器")

    # ---- 个股行情同步 ----
    p_sync = sub.add_parser("sync", help="同步个股行情")
    p_sync.add_argument("ts_code", type=str, help="股票代码 如 000001.SZ")
    p_sync.add_argument("start", type=str, help="起始日期 YYYYMMDD")
    p_sync.add_argument("end", type=str, help="结束日期 YYYYMMDD")
    p_sync.add_argument("--source", type=str, default=None, help="数据源 (默认 akshare)")
    p_sync.add_argument("--adj", type=str, default=None, help="复权方式 qfq/hfq")
    p_sync.add_argument("--sync", action="store_true", help="阻塞等待完成（默认异步提交）")

    p_sync_list = sub.add_parser("sync-list", help="列出同步任务")
    p_sync_list.add_argument("--status", type=str, default=None, help="按状态过滤")
    p_sync_list.add_argument("--ts-code", type=str, default=None, help="按股票代码过滤")
    p_sync_list.add_argument("--limit", type=int, default=20)

    p_sync_status = sub.add_parser("sync-status", help="查看同步任务状态")
    p_sync_status.add_argument("task_id", type=str)

    p_sync_cancel = sub.add_parser("sync-cancel", help="取消同步任务")
    p_sync_cancel.add_argument("task_id", type=str)

    p_sched_add = sub.add_parser("sync-schedule-add", help="添加同步计划")
    p_sched_add.add_argument("ts_code", type=str, help="股票代码")
    p_sched_add.add_argument("start", type=str, help="起始日期 YYYYMMDD")
    p_sched_add.add_argument("end", type=str, nargs="?", default=None, help="结束日期（可选，空=无限期）")
    p_sched_add.add_argument("--freq", type=str, default="daily", choices=["once", "daily", "weekly"])
    p_sched_add.add_argument("--source", type=str, default=None)

    sub.add_parser("sync-schedule-list", help="列出同步计划")

    p_sched_rm = sub.add_parser("sync-schedule-remove", help="删除同步计划")
    p_sched_rm.add_argument("schedule_id", type=int)

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.command == "init-db":
        init_db()
        print("数据库初始化完成")

    elif args.command == "reset-db":
        import os
        from backend.config import get_db_url
        url = get_db_url()
        if url.startswith("sqlite:///"):
            db_path = url.replace("sqlite:///", "")
            if os.path.exists(db_path):
                confirm = input(f"确认删除 {db_path} 并重建数据库? (y/N): ")
                if confirm.lower() != 'y':
                    print("已取消")
                    return
                os.remove(db_path)
                print("旧数据库已删除")
            init_db()
            print("数据库已重建")
        else:
            print("非 SQLite 数据库，请手动处理")

    elif args.command == "update-stocks":
        n = update_stock_basic()
        print(f"更新股票信息 {n} 条")

    elif args.command == "fetch":
        td = _parse_date(args.date)
        n = update_daily_quotes(td)
        print(f"入库行情 {n} 条")

    elif args.command == "factors":
        td = _parse_date(args.date)
        n = compute_all_factors(td)
        print(f"入库因子得分 {n} 条")

    elif args.command == "select":
        td = _parse_date(args.date)
        n = run_selection(td)
        print(f"选股结果 {n} 条")

    elif args.command == "run":
        td = _parse_date(args.date) if args.date else None
        if td is None:
            td = fetch_latest_trade_date()
        result = run_daily_pipeline(td)
        print(f"流水线结果: {result}")

    elif args.command == "init-history":
        end = date.today()
        start = end - timedelta(days=args.days)
        init_history(start, end)

    elif args.command == "fetch-financial":
        from backend.fetcher.data_fetcher import update_financial_data_bulk
        stock_list = None
        if args.limit:
            from backend.storage import get_session, repository as repo
            with get_session() as s:
                stock_list = [st.ts_code for st in repo.get_all_stocks(s)[:args.limit]]
        result = update_financial_data_bulk(stock_list=stock_list, skip_ocf=args.skip_ocf)
        print(f"\n财务数据批量抓取完成:")
        print(f"  总数:   {result['total']}")
        print(f"  成功:   {result['success']}")
        print(f"  失败:   {result['failed']}")
        print(f"  已缓存: {result['skipped']}")
        print(f"  耗时:   {result['elapsed']}s")

    elif args.command == "serve":
        import uvicorn
        from backend.config import load_config
        api_cfg = load_config().get("api", {})
        uvicorn.run(
            "backend.api:app",
            host=api_cfg.get("host", "0.0.0.0"),
            port=api_cfg.get("port", 8000),
            reload=True,
        )

    elif args.command == "schedule":
        from backend.scheduler import start_scheduler
        start_scheduler()

    # ---- 个股行情同步 ----
    elif args.command == "sync":
        from backend.sync import submit_sync, run_sync
        start = _parse_date(args.start)
        end = _parse_date(args.end)
        if args.sync:
            # 阻塞模式：仅创建任务不提交后台，由当前进程直接执行
            task_id = submit_sync(
                args.ts_code, start, end,
                data_source=args.source, adj=args.adj, submit=False,
            )
            print(f"任务已创建（阻塞模式）: {task_id}")
            run_sync(task_id)
        else:
            # 异步模式：提交到后台线程池
            task_id = submit_sync(
                args.ts_code, start, end,
                data_source=args.source, adj=args.adj,
            )
            print(f"任务已提交（异步）: {task_id}")
        from backend.storage import get_session
        from backend.storage import repository as repo
        with get_session() as s:
            t = repo.get_sync_task(s, task_id)
            print(f"状态: {t.status}")
            print(f"  fetched={t.records_fetched} upserted={t.records_upserted} skipped={t.records_skipped}")
            print(f"  校验错误: {t.validation_error_count}")
            if t.error_message:
                print(f"  错误: {t.error_message}")

    elif args.command == "sync-list":
        from backend.storage import get_session, repository as repo
        with get_session() as s:
            tasks = repo.list_sync_tasks(
                s, status=args.status, ts_code=args.ts_code, limit=args.limit
            )
            if not tasks:
                print("无同步任务")
            for t in tasks:
                print(f"{t.task_id[:8]}..  {t.ts_code:<12} {t.status:<10} "
                      f"{t.start_date}~{t.end_date}  fetched={t.records_fetched}")

    elif args.command == "sync-status":
        from backend.storage import get_session, repository as repo
        with get_session() as s:
            t = repo.get_sync_task(s, args.task_id)
            if not t:
                print("任务不存在")
            else:
                print(f"task_id:         {t.task_id}")
                print(f"ts_code:         {t.ts_code}")
                print(f"range:           {t.start_date} ~ {t.end_date}")
                print(f"data_source:     {t.data_source} (adj={t.adj})")
                print(f"status:          {t.status}")
                print(f"fetched/upserted/skipped: {t.records_fetched}/{t.records_upserted}/{t.records_skipped}")
                print(f"last_synced_date: {t.last_synced_date}")
                print(f"validation_errors: {t.validation_error_count}")
                print(f"attempt:         {t.attempt}")
                if t.started_at:
                    print(f"started_at:      {t.started_at}")
                if t.completed_at:
                    print(f"completed_at:    {t.completed_at}")
                if t.error_message:
                    print(f"error:           {t.error_message}")

    elif args.command == "sync-cancel":
        from backend.storage import get_session, repository as repo
        with get_session() as s:
            t = repo.update_sync_task(s, args.task_id, status="cancelled")
        print(f"已取消: {args.task_id}" if t else "任务不存在")

    elif args.command == "sync-schedule-add":
        from backend.sync import add_schedule
        start = _parse_date(args.start)
        end = _parse_date(args.end) if args.end else None
        sid = add_schedule(args.ts_code, start, end, args.freq, data_source=args.source)
        print(f"同步计划已创建: id={sid} (freq={args.freq})")

    elif args.command == "sync-schedule-list":
        from backend.storage import get_session, repository as repo
        with get_session() as s:
            scheds = repo.list_sync_schedules(s)
            if not scheds:
                print("无同步计划")
            for sc in scheds:
                print(f"id={sc.id:<4} {sc.ts_code:<12} {sc.frequency:<8} "
                      f"enabled={int(sc.enabled)}  next={sc.next_run_at}  "
                      f"range={sc.start_date}~{sc.end_date or '∞'}")

    elif args.command == "sync-schedule-remove":
        from backend.storage import get_session, repository as repo
        with get_session() as s:
            ok = repo.delete_sync_schedule(s, args.schedule_id)
        print("已删除" if ok else "未找到")

    elif args.command == "analyze":
        from backend.analysis import analyze_factors
        start = _parse_date(args.start)
        end = _parse_date(args.end)
        results = analyze_factors(start, end, holding_days=args.holding_days)
        print("\n===== 因子 IC 分析结果 =====")
        print(f"{'因子':<15} {'IC均值':>10} {'ICIR':>10} {'IC胜率':>10} {'RankIC均值':>12} {'RankICIR':>12}")
        print("-" * 75)
        for fname, res in results.items():
            ic = f"{res.get('ic_mean', 0):.4f}" if res.get('ic_mean') is not None else "N/A"
            icir = f"{res.get('icir', 0):.4f}" if res.get('icir') is not None else "N/A"
            ic_win = f"{res.get('ic_positive_ratio', 0)*100:.1f}%" if res.get('ic_positive_ratio') is not None else "N/A"
            ric = f"{res.get('rank_ic_mean', 0):.4f}" if res.get('rank_ic_mean') is not None else "N/A"
            ricir = f"{res.get('rank_icir', 0):.4f}" if res.get('rank_icir') is not None else "N/A"
            print(f"{fname:<15} {ic:>10} {icir:>10} {ic_win:>10} {ric:>12} {ricir:>12}")
        print()

    elif args.command == "optimize":
        from backend.analysis import analyze_factors
        from backend.analysis.optimizer import optimize_weights, group_weights_from_factor_weights
        start = _parse_date(args.start)
        end = _parse_date(args.end)
        print(f"分析因子 IC 中... ({start} ~ {end})")
        ic_results = analyze_factors(start, end)
        weights = optimize_weights(ic_results, method=args.method, min_ic=args.min_ic)
        from backend.factors.composite import FACTOR_GROUPS
        group_w = group_weights_from_factor_weights(weights, FACTOR_GROUPS)
        print("\n===== 优化后因子权重 =====")
        for fname, w in sorted(weights.items(), key=lambda x: -x[1]):
            print(f"  {fname:<20} {w*100:6.2f}%")
        print("\n===== 分组权重 =====")
        for gname, w in group_w.items():
            print(f"  {gname:<20} {w*100:6.2f}%")
        print()

    elif args.command == "backtest":
        from backend.analysis.backtest import run_backtest
        start = _parse_date(args.start)
        end = _parse_date(args.end)
        print(f"回测中... ({start} ~ {end}, Top{args.top_n}, 调仓频率={args.rebalance_freq})")
        result = run_backtest(
            start_date=start,
            end_date=end,
            top_n=args.top_n,
            rebalance_freq=args.rebalance_freq,
            transaction_cost=args.cost,
        )
        print("\n===== 回测结果 =====")
        print(f"  总收益率:     {result.total_return*100:.2f}%")
        print(f"  年化收益率:   {result.annual_return*100:.2f}%")
        print(f"  年化波动率:   {result.annual_vol*100:.2f}%")
        print(f"  夏普比率:     {result.sharpe:.2f}")
        print(f"  最大回撤:     {result.max_drawdown*100:.2f}% ({result.max_drawdown_date})")
        print(f"  胜率:         {result.win_rate*100:.1f}%")
        print(f"  盈亏比:       {result.profit_factor:.2f}")
        print(f"  调仓次数:     {result.rebalance_count}")
        print()


if __name__ == "__main__":
    main()
