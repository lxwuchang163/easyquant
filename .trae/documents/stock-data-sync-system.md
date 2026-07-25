# Per-Stock Daily Market Data Synchronization System

## Context

The quant project currently fetches full-market daily quotes via `update_daily_quotes()` (one trade date at a time), but has no mechanism to synchronize **individual stock history** over an arbitrary date range with robust error handling, resumability, status reporting, and scheduling. The existing `update_stock_history()` in `backend/fetcher/data_fetcher.py` does a simple fetch+upsert with no retry, no validation, no progress tracking, and no status surface.

This plan adds a dedicated per-stock sync subsystem that:
- Syncs OHLCV + amount + pct_chg + pre_close for one stock over [start, end]
- Runs **on-demand** (CLI + async API with status polling) and **scheduled** (DB-driven recurring plans)
- Prefers **akshare** as the data source (akshare's `stock_zh_a_hist` works well for individual stocks; decoupled from the pipeline's global `data_source`)
- Handles network/API-limit errors with retry+backoff, validates data integrity, resumes from the last synced date, and reports progress/completion via a `SyncTask` table

User decisions: async + status polling; DB-driven dynamic scheduling; database-only storage (no CSV); akshare preferred for sync.

## Architecture

New package `backend/sync/` plus additive changes to existing modules. Reuses `DailyQuote` table (already indexed), `upsert_daily_quotes` (already batched), and the `DataProvider` abstraction.

```
backend/
├── storage/
│   ├── __init__.py          [MODIFY] WAL + busy_timeout pragma (concurrency fix, benefits all)
│   ├── models.py            [MODIFY] add SyncSchedule, SyncTask
│   └── repository.py        [MODIFY] add sync_* repo functions
├── fetcher/
│   ├── base.py              [MODIFY] add ProviderError + get_stock_history_strict (default impl)
│   ├── akshare_provider.py  [MODIFY] add get_stock_history_strict override + extract _df_to_records helper
│   ├── tushare_provider.py  [NO CHANGE] inherits default (already raises)
│   └── data_fetcher.py      [MODIFY] add make_provider(source, adj)
├── sync/                    [NEW PACKAGE]
│   ├── __init__.py          exports
│   ├── validator.py         validate_quotes(records) -> (valid, dropped, errors)
│   ├── runtime.py           ThreadPoolExecutor singleton + recover_interrupted_tasks()
│   ├── engine.py            submit_sync(), run_sync(task_id) with retry/resume/verify
│   └── scheduling.py        process_due_schedules(), add_schedule()
├── api.py                   [MODIFY] add /api/sync/* routes + recovery on startup
├── cli.py                   [MODIFY] add sync, sync-list, sync-status, sync-cancel, sync-schedule-* commands
├── scheduler.py             [MODIFY] add IntervalTrigger polling job for due schedules
└── config.py                [NO CHANGE]
config/settings.yaml         [MODIFY] add sync section
```

## File-by-File Changes

### 1. `config/settings.yaml` — add sync config
```yaml
sync:
  data_source: akshare        # sync-specific source, independent of global data_source
  adj: "qfq"
  retry: { max_attempts: 3, backoff: 2.0 }   # exponential backoff seconds
  chunk_days: 90              # per-chunk calendar days (~60 trade days)
  inter_chunk_sleep: 0.5
  db_lock_retry: 3
  db_lock_backoff: 1.0
  max_workers: 2              # background thread pool size
  task_staleness_minutes: 30  # running task threshold for restart recovery
  scheduler_poll_minutes: 5
```

### 2. `backend/storage/__init__.py` — SQLite WAL + busy_timeout
Add `connect_args={"timeout": 30}` and a `@event.listens_for(engine, "connect")` that runs `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=30000;`. Highest-leverage concurrency fix — allows concurrent scheduler+API writes. Benefits all existing code.

### 3. `backend/storage/models.py` — add two models
Add imports `DateTime, Boolean, Text` and `from datetime import datetime`. Flat convention (no FK, no relationship), matching existing models.

- **SyncSchedule**: `id, ts_code(idx), start_date, end_date(nullable=NULL=indefinite), frequency(once/daily/weekly), adj, data_source, enabled, next_run_at(idx), last_run_at, last_task_id, timezone, created_at, updated_at`. Index `ix_schedule_enabled_next` on (enabled, next_run_at).
- **SyncTask**: `id, task_id(uuid unique idx), schedule_id(nullable idx), ts_code(idx), start_date, end_date, adj, data_source, status(pending/running/completed/failed/cancelled)(idx), records_fetched, records_upserted, records_skipped, validation_error_count, validation_details(Text JSON), last_synced_date(resume point), error_message(Text), attempt, started_at, completed_at, created_at, updated_at`. Index `ix_task_status_created` on (status, created_at). Both get `to_dict()`.

`init_db()`'s `Base.metadata.create_all` picks up new tables automatically — no migration.

### 4. `backend/fetcher/base.py` — ProviderError + strict method (additive)
```python
class ProviderError(Exception): """Provider failure (network/rate-limit), retriable"""

class DataProvider(ABC):
    # ... existing abstract methods unchanged ...
    def get_stock_history_strict(self, ts_code, start_date, end_date, adj="qfq") -> list[dict]:
        """Strict mode: raise ProviderError on failure. Default: delegate to lenient get_stock_history."""
        return self.get_stock_history(ts_code, start_date, end_date, adj=adj)
```

### 5. `backend/fetcher/akshare_provider.py` — strict override + refactor
Extract the existing df→records mapping (lines 173-201) into `_df_to_records(self, df, ts_code)` helper, used by both `get_stock_history` (unchanged behavior) and new `get_stock_history_strict`. The strict variant catches exceptions, sleeps `_API_INTERVAL` (so retry storms don't hammer the API — the lenient version only sleeps on success), and re-raises as `ProviderError`. Empty df still returns `[]` (genuine no-data). TushareProvider inherits the default (it already raises naturally).

### 6. `backend/fetcher/data_fetcher.py` — make_provider factory
```python
def make_provider(source: str | None = None, adj: str | None = None) -> DataProvider:
    """New non-singleton provider instance for sync. source priority: arg -> sync.data_source -> global data_source."""
```
`get_provider()` unchanged.

### 7. `backend/sync/validator.py` — pure validation
`validate_quotes(records) -> (valid_records, dropped_count, error_details)`. Checks: OHLC non-null and >0; `high >= max(open,close,low) - 0.01`; `low <= min(open,close,high) + 0.01`; `vol>=0`; `amount>=0`; `pct_chg` within 0.5pp of `(close/pre_close - 1)*100` when pre_close>0. Invalid records dropped (not upserted), counted.

### 8. `backend/sync/runtime.py` — executor + recovery
- `get_executor()`: module-level `ThreadPoolExecutor(max_workers=sync.max_workers)`.
- `new_task_id()`: `uuid.uuid4().hex`.
- `recover_interrupted_tasks()`: find `running` tasks older than `task_staleness_minutes`, mark `failed` with `error_message="interrupted by process restart"`. Called on API startup. No auto-requeue (avoids duplicate work).

### 9. `backend/sync/engine.py` — core
- `submit_sync(ts_code, start, end, data_source?, adj?, schedule_id?) -> task_id`: dedup via `find_active_task_for_stock(ts_code, within_hours=1)`; create SyncTask(pending); submit `run_sync` to executor; return task_id.
- `run_sync(task_id)`: load task; set status=running; compute resume start from `last_synced_date+1`; split range into 90-day chunks; per chunk: check cancellation (poll status), `_fetch_with_retry` (max_attempts × exponential backoff, catches `ProviderError`), `validate_quotes`, `_upsert_with_lock_retry` (catches `OperationalError` "locked", retries `db_lock_retry` times), advance `last_synced_date` in independent transaction; after all chunks: `_verify` (count + gap detection >7 calendar days), set status=completed + counts + validation_details JSON; on exception: status=failed + error_message.
- Helpers: `_fetch_with_retry`, `_upsert_with_lock_retry`, `_verify`, `_split_date_range`.

### 10. `backend/sync/scheduling.py` — schedule processing
- `process_due_schedules() -> int`: query `get_due_schedules(now)`, for each: if `end_date` passed → disable; else `submit_sync(...)` + update `last_run_at`/`last_task_id`/`next_run_at` (daily=+1d, weekly=+1w, once=disable).
- `add_schedule(...) -> schedule_id`: create SyncSchedule with `next_run_at=now` (immediately runnable).

### 11. `backend/storage/repository.py` — sync CRUD (additive, matches existing pattern)
`create_sync_task, update_sync_task, get_sync_task, list_sync_tasks, find_active_task_for_stock, create_sync_schedule, get_sync_schedule, list_sync_schedules, delete_sync_schedule, update_sync_schedule, get_due_schedules, count_quotes_in_range, get_quote_dates_in_range`. All take `session` first arg.

### 12. `backend/api.py` — sync routes (additive)
Pydantic models `SyncRequest`, `ScheduleRequest`. Routes: `POST /api/sync` (returns task_id), `GET /api/sync/status/{task_id}`, `GET /api/sync/tasks`, `POST /api/sync/cancel/{task_id}`, `POST /api/sync/schedules`, `GET /api/sync/schedules`, `DELETE /api/sync/schedules/{id}`. Add `recover_interrupted_tasks()` to existing `_startup`.

### 13. `backend/cli.py` — subcommands (additive)
`sync TS_CODE START END [--source] [--adj] [--sync]` (--sync = block until done, runs `run_sync` inline), `sync-list [--status] [--ts-code]`, `sync-status TASK_ID`, `sync-cancel TASK_ID`, `sync-schedule-add TS_CODE START [END] --freq`, `sync-schedule-list`, `sync-schedule-remove ID`. Reuse existing `_parse_date`.

### 14. `backend/scheduler.py` — polling job (additive)
Add `_sync_poll_job()` calling `process_due_schedules()` in try/except, registered with `IntervalTrigger(minutes=scheduler_poll_minutes)`. Existing daily_pipeline job unchanged.

## Implementation Sequencing

**Phase 1 — Foundation (no behavior change):** settings.yaml → storage/__init__.py (WAL) → base.py (ProviderError+strict default) → akshare_provider.py (strict+refactor) → data_fetcher.py (make_provider) → models.py (SyncSchedule+SyncTask) → run `init-db`.

**Phase 2 — Core sync:** repository.py (sync funcs) → sync/validator.py → sync/runtime.py → sync/engine.py → sync/scheduling.py → sync/__init__.py.

**Phase 3 — Interfaces:** api.py (routes+startup recovery) → cli.py (commands) → scheduler.py (polling job).

## Verification

1. `python -m backend.cli init-db` — confirm `sync_schedules` + `sync_tasks` tables created (additive; existing tables untouched).
2. **CLI blocking smoke test:** `python -m backend.cli sync 000001.SZ 20240101 20240331 --sync --source akshare` → expect fetched/upserted counts printed, status=completed.
3. `python -m backend.cli sync-status <task_id>` → verify records_fetched/upserted, last_synced_date, validation_error_count, gaps in validation_details.
4. **Resume test:** cancel a multi-chunk sync mid-run (or kill process), re-run `sync ... --sync` with same range → confirm it resumes from `last_synced_date` (log shows "断点续传").
5. **API async test:** `python -m backend.cli serve`; `POST /api/sync` with small range → returns task_id immediately; poll `GET /api/sync/status/{task_id}` until status=completed.
6. **Schedule test:** `python -m backend.cli sync-schedule-add 000001.SZ 20240101 --freq daily`; `python -m backend.cli schedule`; verify polling picks it up within `scheduler_poll_minutes` and `last_task_id` is set on the schedule.
7. **Dedup test:** submit two `POST /api/sync` for same ts_code within 1 hour → second returns same task_id.
8. **Validation test:** sync a stock with known suspended days → confirm `validation_error_count` and `validation_details.gaps` populated, no invalid rows written.

## Key Design Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Strict provider method | Additive `get_stock_history_strict` | Non-breaking; clean retry contract for engine |
| Provider factory | `make_provider(source, adj)` | Per-task instance; decoupled from global singleton |
| Background exec | Module `ThreadPoolExecutor` (max_workers=2) | Survives across requests; inspectable |
| Resume | `last_synced_date` per task, advanced after each chunk commit | Simple, atomic, safe |
| Verification | Per-record validate pre-upsert + post-sync count/gap check | Defense in depth |
| SQLite concurrency | WAL + busy_timeout=30s + engine OperationalError retry | Minimal code, benefits all |
| Dedup | `find_active_task_for_stock` within 1h | Prevents scheduler+API duplicate work |
| Process restart | `recover_interrupted_tasks()` marks stale running→failed | Safe; no auto-requeue |
| Cancellation | Engine polls status each chunk | Cooperative, no thread kill |
| `once` schedule | Set enabled=0 after run (keep row) | Audit trail |
| Record counters | Split fetched/upserted/skipped | Unambiguous reporting |

## Risks

- **`serve` uses `reload=True`** — long syncs die on file change. Mitigation: `recover_interrupted_tasks()` on startup; for long backfills use `cli sync ... --sync` (blocking) or non-reload uvicorn.
- **akshare IP throttling** — `inter_chunk_sleep=0.5` + exponential backoff. Multi-year backfills take longer; documented as expected.
- **akshare returns `[]` for suspended ranges** — engine continues per chunk; flags warning only if ALL chunks empty AND stock exists in StockBasic.
- **No tests in project** — recommend adding `tests/test_sync_validator.py` + `tests/test_sync_chunking.py` (pure logic). Out of scope for this change.
