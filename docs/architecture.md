# System Architecture

This document describes the high-level architecture, component boundaries, request/task data flows, and core design decisions of the **Sudoku & Killer Sudoku Solver** platform (Python 3.14, Django 6.0, PostgreSQL 17, Redis 7, TypeScript 7.0, Tailwind CSS v4, and Vite 8).

---

## High-Level Component Architecture

```mermaid
flowchart TD
    Browser["Browser Client (TypeScript 7.0 + Tailwind CSS v4 + Vite 8)"]

    subgraph DjangoWeb["Django 6.0 Web Application (Gunicorn + WhiteNoise)"]
        Middleware["RequestCorrelationMiddleware + Native CSP Middleware"]
        WebViews["Web Views & Django 6.0 Template Partials (puzzles, accounts)"]
        ApiViews["Versioned Public REST API (/api/v1/, RFC 9457, OpenAPI 3.1.0)"]
        OpsViews["Ops & Security Endpoints (/healthz/, /readyz/, /ops/metrics/, /csp-report/)"]
        SolverSvc["Solver & Guard Services (solver_service, rate_limit, guards, ocr_service)"]
    end

    subgraph Redis["Redis 7"]
        Cache["Solve Cache (puzzle:solve:v1:hash, TTL 3600s)"]
        RateLimit["Sliding-Window Rate Limiter & Concurrent Job Slots"]
        Queues["RQ Queues (default, solver, generator, ocr)"]
    end

    subgraph Workers["RQ Background Workers (django_tasks_rq.RQBackend)"]
        DefaultW["default Worker (ping_worker, send_account_email_task)"]
        SolverW["solver Worker (solve_puzzle_task)"]
        GenW["generator Worker (replenish_puzzle_pool_task, generate_daily_challenges_task)"]
        OcrW["ocr Worker (process_ocr_import_task)"]
    end

    subgraph Postgres["PostgreSQL 17"]
        Models["Tables: Puzzle, SolveJob, DailyChallenge, SolveAttempt, OCRImportJob, User, SavedPuzzle, APIKey"]
    end

    Engine["Pure-Python sudoku_engine (Zero Django Imports: Exact Solver, Logical Hints, Grading, Generator, CLI)"]

    Browser <-->|"HTML, Template Partials, JSON API, Static Assets"| Middleware
    Middleware --> WebViews
    Middleware --> ApiViews
    Middleware --> OpsViews

    WebViews --> SolverSvc
    ApiViews --> SolverSvc
    OpsViews --> Postgres
    OpsViews --> Redis

    SolverSvc <-->|"Read/Write Cached Solutions"| Cache
    SolverSvc <-->|"Check Quotas & Job Slots"| RateLimit
    SolverSvc -->|"enqueue_on_commit()"| Queues
    SolverSvc <-->|"Canonical Deduplication & Job Records"| Postgres
    SolverSvc -->|"Validation, Sync Fast-Path Solve, Hints, Generation"| Engine

    Queues --> DefaultW
    Queues --> SolverW
    Queues --> GenW
    Queues --> OcrW

    SolverW <--> Postgres
    SolverW -->|"Warm Cache"| Cache
    SolverW --> Engine

    GenW <--> Postgres
    GenW -->|"Warm Cache"| Cache
    GenW --> Engine

    OcrW <--> Postgres
```

---

## Hybrid Sync/Async Solve Flow

Both the interactive web workspace and `POST /api/v1/solve/` share the same dispatch pipeline (`solve_or_enqueue` in `src/puzzles/services/solver_service.py`). Fast and previously solved puzzles return synchronously with `200 OK`, while hard or explicitly asynchronous solves hand off safely to the `solver` RQ queue after database commit and return `202 Accepted`.

```mermaid
sequenceDiagram
    autonumber
    participant Client as Client (Browser / API)
    participant Web as Django 6.0 Web (solve_or_enqueue)
    participant Engine as Pure-Python sudoku_engine
    participant Redis as Redis 7 (Cache & RQ)
    participant PG as PostgreSQL 17
    participant Worker as RQ Worker (queue: solver)

    Client->>Web: POST /api/v1/solve/ (or Web Partial POST)
    Note over Web: RequestCorrelationMiddleware binds X-Request-ID; auth & Redis sliding-window rate limit checked
    Web->>Engine: SudokuPuzzle.from_dict() + assert_valid_puzzle() + canonical_hash()
    Web->>PG: get_or_create_puzzle(canonical_hash)
    PG-->>Web: Canonical Puzzle row

    Web->>Redis: GET puzzle:solve:v1:<canonical_hash>
    alt Cache Hit (mode-compatible)
        Redis-->>Web: CachedSolvePayload
        Web-->>Client: 200 OK (source="cache")
    else Cache Miss
        Web->>PG: Check Puzzle.solution_status & steps_json
        alt Database Hit (mode-compatible)
            PG-->>Web: Resolved Puzzle fields
            Web->>Redis: SET puzzle:solve:v1:<hash> (TTL 3600s)
            Web-->>Client: 200 OK (source="database")
        else Unresolved or Missing Steps
            alt force_async is false
                Web->>Engine: solve_puzzle(max_solutions=2, timeout=0.15s)
                alt Completed Within 0.15s Sync Budget
                    Engine-->>Web: SolveResult
                    Web->>PG: apply_solve_outcome_to_puzzle()
                    Web->>Redis: SET puzzle:solve:v1:<hash> (TTL 3600s)
                    Web-->>Client: 200 OK (source="sync")
                else Sync Budget Exceeded (Timeout)
                    Engine-->>Web: SolveStatus.TIMEOUT
                end
            end

            Note over Web,PG: Async Handoff (force_async=true or sync timeout)
            Web->>PG: INSERT SolveJob(status="pending", job_token=...)
            Web->>Redis: transaction.on_commit -> enqueue(solve_puzzle_task, solve_job_id, correlation_id)
            Web-->>Client: 202 Accepted (job_token, status_url)

            par Background Execution
                Redis->>Worker: Dequeue solve_puzzle_task
                Worker->>PG: SELECT FOR UPDATE SolveJob -> status="running" (short lock)
                Worker->>Engine: solve_puzzle(max_solutions=2, timeout=15.0s)
                Engine-->>Worker: SolveResult
                Worker->>PG: Atomic update Puzzle + SolveJob (succeeded/timeout/failed)
                Worker->>Redis: SET puzzle:solve:v1:<hash> (warm cache)
            and Client Polling
                loop Until is_terminal == true
                    Client->>Web: GET /api/v1/jobs/<job_token>/
                    Web->>PG: Fetch SolveJob + Puzzle
                    Web-->>Client: 200 OK (status, is_terminal, result?)
                end
            end
        end
    end
```

---

## Key Architectural Boundaries

### 1. Pure-Python `sudoku_engine` Isolation

The solver core (`src/sudoku_engine/`) is a pure-Python package with **zero Django, ORM, Redis, or HTTP dependencies**. It exposes:

- **Immutable domain models** (`SudokuPuzzle`, `KillerCage`, `CellCoord`, `SolveResult`, `SolveStep`, `DifficultyReport`) using frozen, slotted dataclasses.
- **Composable rule constraints** via the `Constraint` protocol and `VariantModifier` enum (`diagonal`, `anti_knight`, `anti_king`), allowing Classic and Killer puzzles to compose additional peer tables and extra 9-cell houses without branching solver internals.
- **Exact & human-style engines**: Bitmask backtracking with MRV/LCV heuristics and Killer cage sum pruning (`solver.py`), a 17-technique human-style logical solver and hint generator (`logical_solver.py`), difficulty grading (`grading.py`), Classic/Killer generators (`generator.py`), and a standalone CLI (`sudoku-solve`).

Keeping `sudoku_engine` isolated enables sub-millisecond unit testing without `DJANGO_SETTINGS_MODULE`, standalone CLI execution, and deterministic benchmarking. See [ADR-001](adr/ADR-001-pure-python-solver-engine.md).

### 2. Django 6.0 Template Partials vs. SPA

Instead of a heavy single-page application (SPA) with duplicated client-side routing and state serialization, the web UI uses **server-rendered Django 6.0 templates** combined with **native Template Partials** (`{% partialdef %}` and `template.html#partial_name` rendering):

- Full page loads render semantic, SEO-friendly HTML (including print views and shareable `/p/<slug>/` permalinks) with initial board data embedded safely.
- Interactive mutations (solving, job polling, single hints, full walkthroughs, Killer combination lookups, Daily Challenge archive filtering, and OCR upload polling) send `fetch()` requests with `X-Partial-Request: true`.
- Django views detect `_is_partial_request(request)` and return targeted HTML fragments such as `puzzles/workspace.html#solve_result`, `#job_pending`, `#hint_panel`, `#walkthrough_panel`, `#ocr_pending`, `puzzles/killer_combinations.html#combination_list`, or `puzzles/daily.html#daily_archive`.
- Lightweight TypeScript 7.0 modules handle low-latency 9×9 board interactions (keyboard navigation, pencil marks, cage drawing, Play Mode timer, and DOM fragment swaps).

### 3. Strict Native CSP Nonce Pipeline

The platform enforces a strict Content Security Policy using Django 6.0's built-in `ContentSecurityPolicyMiddleware` and `django.template.context_processors.csp` (`csp_nonce`), with **zero `'unsafe-inline'`** and **zero `'unsafe-eval'`**:

1. **Policy Construction**: `build_csp_policy()` in `src/config/settings/base.py` configures `default-src 'self'`, `script-src 'self' 'nonce-...'`, `style-src 'self' 'nonce-...'`, `img-src 'self' data:`, `object-src 'none'`, `frame-ancestors 'none'`, `form-action 'self'`, and `report-uri /csp-report/`. Setting `CSP_REPORT_ONLY=true` switches between `SECURE_CSP` and `SECURE_CSP_REPORT_ONLY`.
2. **Vite 8 Asset Injection**: In production, Vite 8 compiles TypeScript 7.0 and Tailwind CSS v4 into `src/static_build/` with `.vite/manifest.json`, which WhiteNoise serves via `CompressedManifestStaticFilesStorage`. The custom `{% vite_asset %}` template tag (`src/config/templatetags/vite_tags.py`) reads the manifest and attaches `nonce="{{ csp_nonce }}"` to every emitted `<script>` and `<link>` tag.
3. **Violation Ingestion**: Browser CSP reports are posted to `POST /csp-report/` (`src/config/views.py`), which enforces a 16 KiB payload cap, strips control characters via `sanitize_log_value()`, and logs structured warnings to the `config.security` logger.

See [ADR-003](adr/ADR-003-vite-staticfiles-strict-csp.md).

### 4. Background Tasks & Queue Isolation

Asynchronous workloads use Django 6.0's native `django.tasks` (`@task(queue_name=...)`) backed by `django_tasks_rq.RQBackend` over Redis 7 (`src/config/settings/base.py` and `src/puzzles/tasks.py`). Work is partitioned into four queues so slow CPU-bound jobs cannot starve fast operational tasks:

| Queue | Tasks | Purpose |
| :--- | :--- | :--- |
| `default` | `ping_worker`, `send_account_email_task` | Worker health diagnostics and transactional account emails. |
| `solver` | `solve_puzzle_task` | Hard/adversarial exact solves and logical step generation (15s default budget). |
| `generator` | `replenish_puzzle_pool_task`, `generate_daily_challenges_task` | Curated puzzle pool replenishment and UTC daily challenge scheduling (20s default budget). |
| `ocr` | `process_ocr_import_task` | Photo/screenshot OCR extraction with unconditional temp-file cleanup in `finally`. |

All task dispatches use `enqueue_on_commit()` (`transaction.on_commit`), preventing RQ workers from reading uncommitted database rows. Workers claim jobs with short `select_for_update()` transactions, release the database lock before running CPU-intensive engine code, and treat already-terminal jobs as idempotent no-ops. See [ADR-002](adr/ADR-002-django-6-tasks-rq-vs-db.md).

### 5. End-to-End Correlation ID Propagation (HTTP → RQ Workers)

Structured JSON logging (`src/config/logging_utils.py`) traces a single user action across Gunicorn web workers and asynchronous RQ workers:

1. **HTTP Ingress**: `RequestCorrelationMiddleware` (`src/config/middleware.py`) is the outermost middleware. It reads `X-Request-ID` from the incoming request, validates it against `^[A-Za-z0-9_-]{1,64}$` via `sanitize_correlation_id()`, or generates a 16-character hex ID via `secrets.token_hex(8)`.
2. **Context Binding**: The ID is stored in a `contextvars.ContextVar` (`set_correlation_id`), automatically attached to every log record by `CorrelationIdFilter` and serialized as JSON by `JsonLogFormatter`, echoed back in the `X-Request-ID` HTTP response header, and reset in a `finally` block after emitting an `http_request_completed` log entry.
3. **Cross-Process Propagation**: When `solve_or_enqueue()` or the OCR upload view enqueues a background task, it reads `get_correlation_id()` and passes `correlation_id` as an explicit JSON-serializable task argument to `solve_puzzle_task` or `process_ocr_import_task`.
4. **Worker Rebinding**: Inside the RQ worker, `_bind_task_correlation_id()` sanitizes and rebinds the `contextvars` variable for the duration of the task and resets it in `finally`, ensuring web and worker logs share the exact same `correlation_id`.

### 6. Anonymous-First Persistence & Data Model

Core solver, hint, Daily Challenge, and permalink features require **no account**. Optional accounts use a custom `accounts.User` (`AUTH_USER_MODEL`) locked before initial migrations (see [ADR-004](adr/ADR-004-custom-user-anonymous-first.md)).

| Model | App | Primary Responsibility |
| :--- | :--- | :--- |
| `Puzzle` | `puzzles` | Canonical Classic/Killer puzzle (`slug`, `canonical_hash`, `givens`, `cages_json`, `modifiers_json`), cached `solution`/`second_solution`, `solution_status`, `difficulty_tier`/`score`, `steps_json`, and `is_pool_puzzle` flag. |
| `SolveJob` | `puzzles` | Async solve lifecycle (`job_token`, `mode`, `status`, `duration_ms`, `error_message`, timestamps) linked to `Puzzle`. |
| `DailyChallenge` | `puzzles` | Scheduled UTC daily puzzle publication, unique per `(challenge_date, variant)`. |
| `SolveAttempt` | `puzzles` | Completed play session metrics (`elapsed_seconds`, `hints_used`, `mistakes_count`) linked to optional `User`, `DailyChallenge`, and anonymous `session_token`. |
| `OCRImportJob` | `puzzles` | Async photo/screenshot OCR extraction job (`job_token`, `status`, `extracted_grid`, `confidences_json`). |
| `User` | `accounts` | Custom user model extending Django's `AbstractUser`. |
| `SavedPuzzle` | `puzzles` | User-bookmarked puzzle library entry, unique per `(user, puzzle)`. |
| `APIKey` | `api` | Salted SHA-256-hashed, revocable `/api/v1/` API key (`key_prefix`, `key_salt`, `key_hash`, `rate_limit_per_min`, `is_revoked`, `last_used_at`). |

### 7. Operational & Health Endpoints

- `GET /healthz/` — Lightweight liveness probe (`200 OK` `{"status": "ok"}`).
- `GET /readyz/` — Dependency readiness probe verifying PostgreSQL (`SELECT 1`) and Redis (ephemeral write/read/delete round-trip); returns `200 OK` or `503 Service Unavailable`.
- `GET /ops/metrics/` — Staff-only (`403` otherwise) operational snapshot reporting `SolveJob`/`OCRImportJob` status counts, `pool_stock` by `(variant, difficulty_tier)`, recent solve latency percentiles (`p50`, `p95`), and per-queue Redis/RQ depths with graceful degradation.
- `POST /csp-report/` — CSP violation report ingestion (`204 No Content`).

---

## Architecture Decision Records (ADRs)

Detailed rationale and trade-off analyses for the core architectural choices live in `docs/adr/`:

- [ADR-001: Pure-Python Solver Engine Decoupled from Django](adr/ADR-001-pure-python-solver-engine.md)
- [ADR-002: Django 6.0 `django.tasks` with `django-tasks-rq` (Redis) vs. `django-tasks-db`](adr/ADR-002-django-6-tasks-rq-vs-db.md)
- [ADR-003: Vite 8 + Tailwind CSS v4 with Django Staticfiles & Strict Native CSP](adr/ADR-003-vite-staticfiles-strict-csp.md)
- [ADR-004: Custom `User` Model & Anonymous-First Persistence Strategy](adr/ADR-004-custom-user-anonymous-first.md)
