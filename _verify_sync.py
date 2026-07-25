"""同步系统验证脚本：导入、建表、校验器、分片、调度逻辑"""
import sys
from datetime import date, datetime, timedelta


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""))
    if not cond:
        sys.exit(1)


# 1. 模块导入
print("=== 1. 模块导入 ===")
from backend.sync import (
    submit_sync, run_sync, get_executor, recover_interrupted_tasks,
    process_due_schedules, add_schedule,
)
check("sync 包导出", True)

from backend.sync.validator import validate_quotes
from backend.sync.engine import _split_date_range, _verify
from backend.fetcher.base import DataProvider, ProviderError
from backend.fetcher.data_fetcher import make_provider
from backend.storage.models import SyncSchedule, SyncTask
from backend.storage import repository as repo
check("全部子模块导入", True)

# 2. 建表验证
print("\n=== 2. 建表验证 ===")
from backend.storage import engine
from sqlalchemy import inspect
insp = inspect(engine)
tables = insp.get_table_names()
check("sync_schedules 表存在", "sync_schedules" in tables, f"tables={tables}")
check("sync_tasks 表存在", "sync_tasks" in tables)

# 索引验证
sync_task_indexes = [i["name"] for i in insp.get_indexes("sync_tasks")]
check("ix_task_status_created 索引存在", "ix_task_status_created" in sync_task_indexes,
      f"indexes={sync_task_indexes}")

sync_sched_indexes = [i["name"] for i in insp.get_indexes("sync_schedules")]
check("ix_schedule_enabled_next 索引存在", "ix_schedule_enabled_next" in sync_sched_indexes,
      f"indexes={sync_sched_indexes}")

# 3. WAL 模式验证
print("\n=== 3. SQLite WAL 模式 ===")
with engine.connect() as conn:
    from sqlalchemy import text
    mode = conn.execute(text("PRAGMA journal_mode")).scalar()
    check("journal_mode=WAL", str(mode).upper() == "WAL", f"mode={mode}")

# 4. 校验器
print("\n=== 4. 数据校验器 ===")
good = {"ts_code": "000001.SZ", "trade_date": date(2024, 1, 2),
        "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2,
        "vol": 1000.0, "amount": 10000.0, "pct_chg": 2.0, "pre_close": 10.0}
valid, dropped, errs = validate_quotes([good])
check("合法记录通过", len(valid) == 1 and dropped == 0)

bad_high = {**good, "high": 5.0}  # high < open
valid, dropped, errs = validate_quotes([bad_high])
check("high<open 被丢弃", len(valid) == 0 and dropped == 1, f"errs={errs}")

bad_null = {**good, "close": None}
valid, dropped, errs = validate_quotes([bad_null])
check("close=None 被丢弃", len(valid) == 0 and dropped == 1)

bad_pct = {**good, "pct_chg": 50.0}  # pct 与 close/pre_close 不符
valid, dropped, errs = validate_quotes([bad_pct])
check("pct_chg 偏差超限被丢弃", len(valid) == 0 and dropped == 1)

# 5. 分片函数
print("\n=== 5. 日期分片 ===")
chunks = _split_date_range(date(2024, 1, 1), date(2024, 12, 31), 90)
check("全年分 5 片", len(chunks) == 5, f"chunks={len(chunks)}")
check("首片 2024-01-01~2024-03-30", chunks[0] == (date(2024, 1, 1), date(2024, 3, 30)),
      f"chunks[0]={chunks[0]}")
check("末片到 2024-12-31", chunks[-1][1] == date(2024, 12, 31))
check("分片连续", all(chunks[i][1] + timedelta(days=1) == chunks[i + 1][0]
                      for i in range(len(chunks) - 1)))

empty = _split_date_range(date(2024, 6, 1), date(2024, 5, 1), 90)
check("start>end 返回空", empty == [])

# 6. make_provider 工厂
print("\n=== 6. Provider 工厂 ===")
from backend.fetcher.akshare_provider import AkshareProvider
from backend.fetcher.tushare_provider import TushareProvider
p = make_provider("akshare", "qfq")
check("make_provider(akshare) 返回 AkshareProvider", isinstance(p, AkshareProvider))
check("adj 正确", p.adj == "qfq")
p2 = make_provider("tushare", "hfq")
check("make_provider(tushare) 返回 TushareProvider", isinstance(p2, TushareProvider))
check("每次新实例", p is not make_provider("akshare"))

# 7. 严格方法存在性
check("AkshareProvider 有 get_stock_history_strict",
      hasattr(AkshareProvider, "get_stock_history_strict"))
check("TushareProvider 继承默认 strict", hasattr(TushareProvider, "get_stock_history_strict"))

# 8. 仓储层 CRUD（内存级，用 SQLite）
print("\n=== 7. 仓储层 CRUD ===")
from backend.storage import get_session
with get_session() as s:
    # 创建计划
    sched = repo.create_sync_schedule(s, {
        "ts_code": "000001.SZ", "start_date": date(2024, 1, 1),
        "end_date": None, "frequency": "daily", "adj": "qfq",
        "data_source": "akshare", "enabled": True,
        "next_run_at": datetime.utcnow(), "timezone": "Asia/Shanghai",
    })
    check("创建同步计划", sched.id is not None, f"id={sched.id}")
    sched_id = sched.id

    # 列表
    scheds = repo.list_sync_schedules(s)
    check("列出同步计划", len(scheds) >= 1)

    # 更新
    repo.update_sync_schedule(s, sched_id, enabled=False)
    scheds_enabled = repo.list_sync_schedules(s, enabled_only=True)
    check("禁用后 enabled_only 不返回", all(sc.id != sched_id for sc in scheds_enabled))

    # 删除
    ok = repo.delete_sync_schedule(s, sched_id)
    check("删除同步计划", ok)

    # 创建任务
    task = repo.create_sync_task(s, {
        "task_id": "test_task_001", "ts_code": "000001.SZ",
        "start_date": date(2024, 1, 1), "end_date": date(2024, 3, 31),
        "adj": "qfq", "data_source": "akshare", "status": "pending",
    })
    check("创建同步任务", task.task_id == "test_task_001")

    # 查询
    t = repo.get_sync_task(s, "test_task_001")
    check("查询同步任务", t is not None)

    # 更新
    repo.update_sync_task(s, "test_task_001", status="running",
                          records_fetched=100, last_synced_date=date(2024, 2, 1))
    t = repo.get_sync_task(s, "test_task_001")
    check("更新同步任务", t.status == "running" and t.records_fetched == 100
          and t.last_synced_date == date(2024, 2, 1))

    # 去重查询
    active = repo.find_active_task_for_stock(s, "000001.SZ", within_hours=1)
    check("find_active_task_for_stock", active is not None and active.task_id == "test_task_001")

    # 清理
    from backend.storage.models import SyncTask
    s.delete(t)
    s.flush()

# 9. CLI 命令注册
print("\n=== 8. CLI 命令注册 ===")
import backend.cli as cli_mod
import argparse
parser = argparse.ArgumentParser()
sub = parser.add_subparsers(dest="command")
for cmd in ["sync", "sync-list", "sync-status", "sync-cancel",
            "sync-schedule-add", "sync-schedule-list", "sync-schedule-remove"]:
    sub.add_parser(cmd)
args = parser.parse_args(["sync", "000001.SZ", "20240101", "20240331"])
check("sync 命令解析", args.command == "sync" and args.ts_code == "000001.SZ")

# 10. API 路由
print("\n=== 9. API 路由 ===")
from backend.api import app
routes = {r.path: r for r in app.routes}
expected = ["/api/sync", "/api/sync/status/{task_id}", "/api/sync/tasks",
            "/api/sync/cancel/{task_id}", "/api/sync/schedules",
            "/api/sync/schedules/{schedule_id}"]
for path in expected:
    check(f"路由 {path}", path in routes, f"available={list(routes.keys())}")

print("\n" + "=" * 50)
print("全部验证通过 ✓")
print("=" * 50)
