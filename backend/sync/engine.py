"""个股行情同步引擎

核心流程：
  创建任务 → 分片抓取（带重试）→ 数据校验 → 入库（带锁重试）
  → 推进断点 → 全量校验 → 标记完成

特性：
- 断点续传：last_synced_date 推进，失败后可从断点继续
- 重试：ProviderError 指数退避重试；SQLite locked 重试
- 取消：每个分片前轮询任务状态，cancelled 则退出
- 校验：单条 OHLC 校验 + 同步后行数/缺口校验
"""
import json
import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy.exc import OperationalError

from backend.config import load_config
from backend.fetcher.base import ProviderError
from backend.fetcher.data_fetcher import make_provider
from backend.storage import get_session
from backend.storage import repository as repo
from backend.sync.runtime import get_executor, new_task_id
from backend.sync.validator import validate_quotes

logger = logging.getLogger(__name__)


def submit_sync(
    ts_code: str,
    start_date: date,
    end_date: date,
    data_source: str | None = None,
    adj: str | None = None,
    schedule_id: int | None = None,
    submit: bool = True,
) -> str:
    """创建 SyncTask 并（可选）提交后台执行。返回 task_id。

    去重：若近 1 小时已有同股票 pending/running 任务，直接复用其 task_id。

    Args:
        submit: True=提交到后台线程池（默认，API/调度器路径）；
                False=仅创建任务不提交（CLI --sync 阻塞路径会自行调用 run_sync）。
    """
    cfg = load_config().get("sync", {})
    src = data_source or cfg.get("data_source", "akshare")
    adj_v = adj or cfg.get("adj", "qfq")

    with get_session() as session:
        existing = repo.find_active_task_for_stock(session, ts_code, within_hours=1)
        if existing:
            logger.info("复用现有任务 %s for %s", existing.task_id, ts_code)
            return existing.task_id

        task_id = new_task_id()
        repo.create_sync_task(session, {
            "task_id": task_id,
            "schedule_id": schedule_id,
            "ts_code": ts_code,
            "start_date": start_date,
            "end_date": end_date,
            "adj": adj_v,
            "data_source": src,
            "status": "pending",
        })

    if submit:
        get_executor().submit(run_sync, task_id)
    logger.info("提交同步任务 %s: %s %s~%s (submit=%s)", task_id, ts_code, start_date, end_date, submit)
    return task_id


def run_sync(task_id: str) -> None:
    """执行同步任务（在后台线程中运行）。

    幂等：可对 pending 或 failed 任务重试执行（failed 时从 last_synced_date 续传）。
    """
    cfg = load_config().get("sync", {})
    chunk_days = cfg.get("chunk_days", 90)
    inter_chunk_sleep = cfg.get("inter_chunk_sleep", 0.5)
    max_attempts = cfg.get("retry", {}).get("max_attempts", 3)
    backoff = cfg.get("retry", {}).get("backoff", 2.0)
    db_lock_retry = cfg.get("db_lock_retry", 3)
    db_lock_backoff = cfg.get("db_lock_backoff", 1.0)

    # 1. 加载任务并标记 running
    with get_session() as session:
        task = repo.get_sync_task(session, task_id)
        if not task:
            logger.error("任务 %s 不存在", task_id)
            return
        if task.status not in ("pending", "failed"):
            logger.warning("任务 %s 状态为 %s，跳过", task_id, task.status)
            return

        ts_code = task.ts_code
        start = task.start_date
        end = task.end_date
        # 断点续传
        if task.last_synced_date:
            start = task.last_synced_date + timedelta(days=1)
            logger.info("任务 %s 从 %s 断点续传", task_id, start)
        src = task.data_source
        adj_v = task.adj

        repo.update_sync_task(
            session, task_id,
            status="running",
            started_at=datetime.utcnow(),
            attempt=task.attempt + 1,
        )

    provider = make_provider(src, adj_v)

    total_fetched = total_upserted = total_skipped = total_errors = 0
    chunks = _split_date_range(start, end, chunk_days)
    all_errors: list[dict] = []

    try:
        for i, (chunk_start, chunk_end) in enumerate(chunks):
            # 取消检查（每个分片前轮询）
            with get_session() as s:
                t = repo.get_sync_task(s, task_id)
                if t and t.status == "cancelled":
                    logger.info("任务 %s 已取消", task_id)
                    return

            # 带重试的抓取
            records = _fetch_with_retry(
                provider, ts_code, chunk_start, chunk_end, adj_v,
                max_attempts, backoff,
            )

            valid, dropped, errs = validate_quotes(records)
            if dropped:
                logger.warning(
                    "任务 %s 分片 %d 校验丢弃 %d 条", task_id, i, dropped
                )
                all_errors.extend(errs[:20])  # 保留前 20 条错误明细

            # 带锁重试的入库
            upserted = _upsert_with_lock_retry(valid, db_lock_retry, db_lock_backoff)

            total_fetched += len(records)
            total_upserted += upserted
            total_skipped += dropped
            total_errors += len(errs)

            # 推进断点（独立事务，确保 last_synced_date 与已提交数据一致）
            with get_session() as s:
                repo.update_sync_task(
                    s, task_id,
                    last_synced_date=chunk_end,
                    records_fetched=total_fetched,
                    records_upserted=total_upserted,
                    records_skipped=total_skipped,
                    validation_error_count=total_errors,
                )

            logger.info(
                "任务 %s 分片 %d/%d 完成: %s~%s fetched=%d upserted=%d",
                task_id, i + 1, len(chunks), chunk_start, chunk_end,
                len(records), upserted,
            )
            if i < len(chunks) - 1:
                time.sleep(inter_chunk_sleep)

        # 2. 同步后校验
        details = _verify(ts_code, start, end)
        details["fetched"] = total_fetched
        details["upserted"] = total_upserted
        details["skipped"] = total_skipped
        details["validation_errors"] = all_errors

        # 全空检查
        if total_fetched == 0:
            with get_session() as s:
                stock = repo.get_stock(s, ts_code)
            if stock:
                details["warning"] = "stock exists but no data returned"

        # 3. 标记完成
        with get_session() as s:
            repo.update_sync_task(
                s, task_id,
                status="completed",
                records_fetched=total_fetched,
                records_upserted=total_upserted,
                records_skipped=total_skipped,
                validation_error_count=total_errors,
                validation_details=json.dumps(details, default=str, ensure_ascii=False),
                completed_at=datetime.utcnow(),
            )
        logger.info(
            "任务 %s 完成: fetched=%d upserted=%d skipped=%d",
            task_id, total_fetched, total_upserted, total_skipped,
        )

    except Exception as e:
        logger.exception("任务 %s 失败", task_id)
        with get_session() as s:
            repo.update_sync_task(
                s, task_id,
                status="failed",
                error_message=str(e)[:1000],
                completed_at=datetime.utcnow(),
            )


# ---------- 内部辅助函数 ----------

def _fetch_with_retry(
    provider, ts_code, start, end, adj, max_attempts, backoff
) -> list[dict]:
    """带指数退避重试的抓取。仅 ProviderError 触发重试。"""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return provider.get_stock_history_strict(ts_code, start, end, adj=adj)
        except ProviderError as e:
            last_exc = e
            sleep_s = backoff ** attempt
            logger.warning(
                "抓取 %s %s~%s 第 %d 次失败: %s，休眠 %.1fs",
                ts_code, start, end, attempt, e, sleep_s,
            )
            time.sleep(sleep_s)
    raise ProviderError(f"重试 {max_attempts} 次后仍失败: {last_exc}")


def _upsert_with_lock_retry(
    quotes: list[dict], max_retry: int, backoff: float
) -> int:
    """带 SQLite locked 重试的入库。"""
    if not quotes:
        return 0
    last_exc: Exception | None = None
    for attempt in range(1, max_retry + 1):
        try:
            with get_session() as session:
                return repo.upsert_daily_quotes(session, quotes)
        except OperationalError as e:
            last_exc = e
            if "locked" in str(e).lower() and attempt < max_retry:
                time.sleep(backoff * attempt)
                continue
            raise
    if last_exc:
        raise last_exc
    return 0


def _verify(ts_code: str, start: date, end: date) -> dict:
    """同步后校验：行数 + 缺口检测（日历日间隔 > 7 天视为潜在缺口）"""
    with get_session() as s:
        db_count = repo.count_quotes_in_range(s, ts_code, start, end)
        dates = repo.get_quote_dates_in_range(s, ts_code, start, end)

    gaps = []
    for i in range(1, len(dates)):
        delta = (dates[i] - dates[i - 1]).days
        if delta > 7:
            gaps.append({
                "from": str(dates[i - 1]),
                "to": str(dates[i]),
                "days": delta,
            })

    return {
        "db_count": db_count,
        "gap_count": len(gaps),
        "gaps": gaps[:50],
    }


def _split_date_range(
    start: date, end: date, chunk_days: int
) -> list[tuple[date, date]]:
    """切分日期范围为 [chunk_days] 天的分片（左闭右闭）"""
    if start > end:
        return []
    chunks = []
    cur = start
    while cur <= end:
        nxt = min(cur + timedelta(days=chunk_days - 1), end)
        chunks.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return chunks
