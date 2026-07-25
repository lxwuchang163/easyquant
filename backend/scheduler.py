"""APScheduler 定时任务调度器"""
import logging
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.config import load_config
from backend.pipeline import run_daily_pipeline

logger = logging.getLogger(__name__)


def _daily_job():
    """每日定时任务"""
    logger.info("定时任务触发: %s", datetime.now())
    run_daily_pipeline()


def _sync_poll_job():
    """轮询到期的同步计划并提交同步任务"""
    try:
        from backend.sync import process_due_schedules
        n = process_due_schedules()
        if n:
            logger.info("同步计划轮询: 提交 %d 个任务", n)
    except Exception as e:
        logger.exception("同步计划轮询失败: %s", e)


def start_scheduler():
    """启动调度器（阻塞）"""
    cfg = load_config()
    sched_cfg = cfg.get("scheduler", {})
    run_time = sched_cfg.get("daily_run", "16:30")
    tz = sched_cfg.get("timezone", "Asia/Shanghai")
    hh, mm = run_time.split(":")

    scheduler = BlockingScheduler(timezone=ZoneInfo(tz))
    scheduler.add_job(
        _daily_job,
        CronTrigger(hour=int(hh), minute=int(mm), timezone=ZoneInfo(tz)),
        id="daily_pipeline",
        name="每日量化流水线",
        misfire_grace_time=3600,
    )

    # 同步计划轮询：按配置间隔扫描到期计划
    sync_cfg = cfg.get("sync", {})
    poll_minutes = sync_cfg.get("scheduler_poll_minutes", 5)
    scheduler.add_job(
        _sync_poll_job,
        IntervalTrigger(minutes=poll_minutes, timezone=ZoneInfo(tz)),
        id="sync_schedule_poll",
        name="同步计划轮询",
        misfire_grace_time=300,
    )
    logger.info("同步计划轮询已启用，每 %d 分钟一次", poll_minutes)

    logger.info("调度器已启动，每日 %s %s 运行", run_time, tz)
    logger.info("按 Ctrl+C 退出")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("调度器已停止")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    start_scheduler()
