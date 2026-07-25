"""同步计划调度逻辑

- process_due_schedules(): 扫描到期计划并提交同步任务
- add_schedule(): 创建同步计划（next_run_at=now，立即可执行）
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from backend.config import load_config
from backend.storage import get_session
from backend.storage import repository as repo
from backend.sync.engine import submit_sync

logger = logging.getLogger(__name__)


def process_due_schedules() -> int:
    """扫描到期计划并提交同步任务。返回本次提交的任务数。

    - end_date 已过期的计划自动禁用
    - frequency=once 的计划执行后自动禁用（保留行用于审计）
    """
    tz = ZoneInfo(load_config().get("scheduler", {}).get("timezone", "Asia/Shanghai"))
    now_local = datetime.now(tz).replace(tzinfo=None)

    with get_session() as session:
        due = repo.get_due_schedules(session, now_local)
        submitted = 0
        for sched in due:
            # end_date 过期则禁用
            if sched.end_date and now_local.date() > sched.end_date:
                repo.update_sync_schedule(session, sched.id, enabled=False)
                logger.info("计划 %d 已过期，自动禁用", sched.id)
                continue

            end = sched.end_date or now_local.date()
            task_id = submit_sync(
                sched.ts_code, sched.start_date, end,
                data_source=sched.data_source, adj=sched.adj,
                schedule_id=sched.id,
            )

            next_run = _compute_next_run(sched.frequency, now_local, tz)
            repo.update_sync_schedule(
                session, sched.id,
                last_run_at=now_local,
                last_task_id=task_id,
                next_run_at=next_run,
            )
            # once 计划执行后禁用
            if sched.frequency == "once":
                repo.update_sync_schedule(session, sched.id, enabled=False)

            submitted += 1
            logger.info(
                "计划 %d 提交任务 %s (%s)，下次运行 %s",
                sched.id, task_id, sched.ts_code, next_run,
            )

    return submitted


def _compute_next_run(frequency: str, now: datetime, tz) -> datetime:
    """计算下次运行时间"""
    if frequency == "daily":
        return (now + timedelta(days=1)).replace(
            second=0, microsecond=0
        )
    elif frequency == "weekly":
        return now + timedelta(weeks=1)
    elif frequency == "once":
        return now  # 不会再执行（enabled 已置 0）
    return now + timedelta(days=1)


def add_schedule(
    ts_code: str,
    start_date,
    end_date,
    frequency: str = "daily",
    data_source: str | None = None,
    adj: str | None = None,
) -> int:
    """创建同步计划，返回 schedule_id。

    next_run_at 设为当前时间，使计划立即可被调度器拾取。
    """
    tz = ZoneInfo(load_config().get("scheduler", {}).get("timezone", "Asia/Shanghai"))
    now_local = datetime.now(tz).replace(tzinfo=None)
    cfg = load_config().get("sync", {})

    with get_session() as session:
        sched = repo.create_sync_schedule(session, {
            "ts_code": ts_code,
            "start_date": start_date,
            "end_date": end_date,
            "frequency": frequency,
            "adj": adj or cfg.get("adj", "qfq"),
            "data_source": data_source or cfg.get("data_source", "akshare"),
            "enabled": True,
            "next_run_at": now_local,
            "timezone": str(tz),
        })
        # 在 session 关闭前提取需要的属性，避免 DetachedInstanceError
        sched_id = sched.id
    logger.info(
        "创建同步计划 id=%d: %s %s~%s freq=%s",
        sched_id, ts_code, start_date, end_date, frequency,
    )
    return sched_id
