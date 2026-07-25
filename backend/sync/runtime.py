"""同步任务运行时：线程池 + 中断恢复

- get_executor(): 模块级 ThreadPoolExecutor 单例，供 submit_sync 提交后台任务
- recover_interrupted_tasks(): 进程重启时将过期的 running 任务标记为 failed
"""
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from backend.config import load_config
from backend.storage import get_session
from backend.storage import repository as repo

logger = logging.getLogger(__name__)

_executor: ThreadPoolExecutor | None = None


def get_executor() -> ThreadPoolExecutor:
    """获取同步线程池单例（惰性创建）"""
    global _executor
    if _executor is None:
        cfg = load_config().get("sync", {})
        max_workers = cfg.get("max_workers", 2)
        _executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="sync"
        )
    return _executor


def new_task_id() -> str:
    """生成 32 位 hex 任务 ID（URL 安全，无连字符）"""
    return uuid.uuid4().hex


def recover_interrupted_tasks() -> int:
    """启动时恢复中断的 running 任务：标记为 failed。

    判定标准：status=running 且 started_at 早于 task_staleness_minutes 前。
    不自动重新入队（避免重复工作），用户可手动重新提交。

    Returns:
        恢复（标记为 failed）的任务数
    """
    cfg = load_config().get("sync", {})
    threshold = cfg.get("task_staleness_minutes", 30)
    cutoff = datetime.utcnow() - timedelta(minutes=threshold)

    with get_session() as session:
        tasks = repo.list_sync_tasks(session, status="running", limit=100)
        recovered = 0
        for t in tasks:
            if t.started_at and t.started_at < cutoff:
                repo.update_sync_task(
                    session, t.task_id,
                    status="failed",
                    error_message="interrupted by process restart",
                    completed_at=datetime.utcnow(),
                )
                recovered += 1
        if recovered:
            logger.warning("恢复 %d 个中断任务（标记为 failed）", recovered)
    return recovered
