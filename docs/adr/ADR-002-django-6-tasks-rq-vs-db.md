# ADR-002: Django 6.0 `django.tasks` with `django-tasks-rq` (Redis) vs. `django-tasks-db`

- **Status**: Accepted
- **Date**: 2026-12-12
- **Deciders**: Core Architecture Team

## Context

While most Classic and Killer Sudoku puzzles resolve within the synchronous web fast-path budget, several workloads must execute outside the Gunicorn HTTP request/response cycle to prevent worker starvation and timeouts:

1. **Hard/adversarial solves & step traces** (`solve_puzzle_task` on queue `solver`).
2. **Background puzzle pool replenishment & Daily Challenge generation** (`replenish_puzzle_pool_task`, `generate_daily_challenges_task` on queue `generator`).
3. **Photo/screenshot OCR extraction** (`process_ocr_import_task` on queue `ocr`).
4. **Transactional account emails & worker health diagnostics** (`send_account_email_task`, `ping_worker` on queue `default`).

Django 6.0 introduces the native `django.tasks` framework (`@task(queue_name=...)`, `.enqueue()`, `.call()`), which defines a standard task API while delegating execution to a pluggable backend. We evaluated two production-ready backends for `django.tasks`:

- **`django-tasks-rq`** (backed by Redis 7 and RQ external workers)
- **`django-tasks-db`** (backed by PostgreSQL polling tables)

## Decision

Adopt Django 6.0's native `django.tasks` API backed by **`django-tasks-rq`** (`django_tasks_rq.RQBackend`) over Redis 7, with four isolated queues defined in `src/config/settings/base.py`:

```python
TASK_QUEUES = ["default", "solver", "generator", "ocr"]

TASKS = {
    "default": {
        "BACKEND": "django_tasks_rq.RQBackend",
        "QUEUES": TASK_QUEUES,
    },
}
```

External worker processes run via:

```bash
python src/manage.py rqworker --job-class django_tasks_rq.Job default solver generator ocr
```

All task enqueue sites wrap `.enqueue()` in `puzzles.tasks.enqueue_on_commit()` (`django.db.transaction.on_commit`) so external workers never observe uncommitted `SolveJob` or `OCRImportJob` rows. Application-level job status and results remain persisted in PostgreSQL (`SolveJob`, `OCRImportJob`) with `select_for_update()` state transitions for idempotency.

## Alternatives Considered

### 1. `django-tasks-db` (PostgreSQL-backed queue)
- **Pros**: Eliminates Redis as a broker dependency; task enqueueing participates in the same ACID database transaction as domain writes.
- **Cons**: Adds continuous polling load, row lock contention, and dead-tuple bloat (`VACUUM` pressure) to PostgreSQL as worker concurrency grows. Redis 7 is already provisioned in the stack for hot solution caching (`django.core.cache.backends.redis.RedisCache`) and sliding-window rate limiting, so reusing Redis for RQ adds zero new infrastructure components.

### 2. Celery + Redis/RabbitMQ
- **Pros**: Mature ecosystem with built-in beat scheduler and complex chord/chain workflows.
- **Cons**: Heavyweight dependency footprint, bypasses Django 6.0's native `django.tasks` abstraction, and adds operational complexity unnecessary for self-contained Sudoku solve, generation, and OCR jobs.

### 3. In-process threads or `ImmediateBackend` in production
- **Pros**: Zero worker processes to manage.
- **Cons**: CPU-bound Python solver and OCR workloads contend with Gunicorn workers on the GIL/CPU and are lost on process restarts. `ImmediateBackend` / `DummyBackend` remain ideal for unit tests (`config.settings.test`) only.

## Consequences

### Positive
- **Zero extra infrastructure**: Reuses the existing Redis 7 service alongside Django cache and rate limiting.
- **Sub-millisecond dispatch & queue isolation**: `BLPOP`-based RQ workers wake immediately without polling PostgreSQL, and operators can scale `solver`, `generator`, and `ocr` worker pools independently so heavy OCR or generation jobs never delay interactive solves.
- **Clean framework portability**: Application code depends only on `from django.tasks import task` and `.enqueue()`, allowing future backend swaps without rewriting task definitions.
- **Idempotent state tracking**: PostgreSQL `SolveJob` and `OCRImportJob` models act as the source of truth for job lifecycle (`pending` → `running` → `succeeded` / `failed` / `timeout`), decoupled from ephemeral Redis job metadata.

### Negative
- **Transaction boundary care**: Because Redis is outside PostgreSQL's transaction boundary, all enqueueing must use `enqueue_on_commit()` to avoid race conditions where a worker picks up a job before the DB transaction commits.
- **Operational surface**: Requires running at least one `rqworker` process alongside `web` and monitoring Redis health (`/readyz/`) and queue depths (`/ops/metrics/`).
