"""个股行情同步模块

提供个股日线行情的按需/定时同步能力，支持断点续传、重试、校验与状态追踪。

对外导出：
- submit_sync / run_sync: 提交并执行同步任务
- get_executor / recover_interrupted_tasks: 运行时工具
- process_due_schedules / add_schedule: 同步计划管理
"""
from .engine import submit_sync, run_sync
from .runtime import get_executor, recover_interrupted_tasks
from .scheduling import process_due_schedules, add_schedule

__all__ = [
    "submit_sync",
    "run_sync",
    "get_executor",
    "recover_interrupted_tasks",
    "process_due_schedules",
    "add_schedule",
]
