# Sudoku & Killer Sudoku Solver — Project Plan & GitHub Issues Blueprint

> [!NOTE]
> Repository inspected: [`j01101111sh/sudoku-solver`](https://github.com/j01101111sh/sudoku-solver) currently contains only the initial commit ([README.md](../README.md), [.gitignore](../.gitignore), [LICENSE](../LICENSE)) with no open GitHub issues. This plan is structured for direct import into GitHub Issues and Milestones.

---

## 1. Product Vision & Recommended Features

Beyond a fast Classic and Killer Sudoku solver, the highest-value Sudoku web platforms combine **exact algorithmic solving** with **human-readable learning tools** and **frictionless board ergonomics**. This plan builds a cleanly decoupled pure-Python solver engine + CLI wrapped in a modern Django 6.0 web application.

### Core Capabilities
- **Classic 9×9 & Killer Sudoku Solver**: Fast exact solving with full constraint validation (row/column/box uniqueness, Killer cage sums, no repeated digits inside cages, orthogonal contiguity, and 405-sum coverage checks).
- **Uniqueness Verification & Solution Counter**: Detects whether an input puzzle has **0 solutions** (invalid), **1 unique solution** (well-formed), or **multiple solutions** (under-constrained, showing a second witness).
- **Standalone Python Library & CLI**: Zero-Django core package (`sudoku_engine`) usable directly from Python or the command line (`uv run sudoku-solve`).

### Recommended High-Value Features Included in This Plan
1. **Step-by-Step Human Logic Solver & Hint Engine**: Explains *why* each digit is placed or candidate eliminated (Naked/Hidden Singles, Pairs/Triples, Pointing Pairs, X-Wing, plus Killer-specific **Rule of 45 / Innies & Outies**, **Single-Combination Cages**, and **Cage Splitting**) with single-step "nudge" hints that do not spoil the full puzzle.
2. **Interactive Killer Cage Combination Calculator**: Classic Killer Sudoku companion tool—select target sum, cage size, and optional must-include/exclude digits to instantly view valid non-repeating digit sets (and highlight/filter candidates on the board).
3. **Interactive Killer Cage Drawing & Playable Board**: Click-and-drag cage builder with dashed inner borders and corner sum badges, dual **Solver Mode** and **Play Mode** (timer, corner/center pencil marks, auto-candidates, mistake highlighting, undo/redo).
4. **Difficulty Grader & Background Puzzle Generator**: Technique-weighted difficulty tiers (*Easy → Diabolical*) and an async generator producing unique Classic and Killer puzzles via Django 6.0's Background Tasks framework.
5. **Daily Challenge & Puzzle Archive**: Pre-generated daily Classic and Killer puzzles with archive browsing and personal solve-time/streak tracking.
6. **Import / Export, Shareable Slugs & Print View**: 81-character strings, documented Killer JSON (compatible with common Sudoku community schemas), short `secrets`-generated permalinks (`/p/<slug>/`), and clean `@media print` layouts.
7. **Anonymous-First + Optional Accounts**: Full solving, playing, and sharing with zero signup friction; optional accounts for saved collections, custom puzzles, and solve history.
8. **Versioned Public JSON API & Extensible Variants**: Composable constraint engine enabling **Diagonal (X-Sudoku)**, **Anti-Knight**, and **Anti-King** variants, plus an optional async **Photo/Screenshot OCR Import** workflow.

---

## 2. Technical Architecture & Key Decisions

| Layer | Technology & Standards | Rationale / Integration Notes |
| --- | --- | --- |
| **Language & Runtime** | Python 3.14 | Modern typing syntax, `dataclasses(slots=True, frozen=True)`, `logging`, `secrets`. |
| **Web Framework** | Django 6.0 | Native **Template Partials** (`{% partialdef %}`, `{% partial %}`, `template.html#partial_name`), native **CSP Middleware** (`django.middleware.csp.ContentSecurityPolicyMiddleware` + `SECURE_CSP` + nonce context processor), and native **Background Tasks** (`django.tasks`). |
| **Background Worker** | `django-tasks-rq` (Redis-backed RQ external worker) | Connects Django 6.0's `django.tasks` API directly to the Redis instance already in the stack—avoids Postgres polling overhead while using `ImmediateBackend` / `DummyBackend` in `pytest-django` tests. *(Alternative: `django-tasks-db` if you prefer Postgres-only task persistence.)* |
| **Database & Cache** | PostgreSQL + Redis | PostgreSQL stores puzzles, cages (JSONB + metadata), jobs, daily challenges, and users. Redis serves Django cache (canonical hash → solution), RQ task broker, and sliding-window rate limiting. |
| **Frontend** | TypeScript 7.0 + Tailwind CSS v4 + **Vite** (recommended) or esbuild | TypeScript 7.0 native Go compiler (`tsc --noEmit` with strict defaults). Vite outputs content-hashed bundles + `manifest.json` into Django `STATICFILES_DIRS` (served via `ManifestStaticFilesStorage` + WhiteNoise), preserving strict CSP with zero inline scripts or `eval`. |
| **Quality Tooling** | `uv`, `ruff`, `ty`, `pytest-django` | `uv.lock` committed; `ruff` enforces formatting, `D` docstrings on *all* functions including `tests/**`, `T20` (no `print`), and `S311` (flags `random` to enforce `secrets`); `ty check` enforces strict Python typing. |
| **Containers** | Multi-stage Docker + Docker Compose | Separate Node build stage, `uv` Python dependency stage, and minimal non-root runtime stage. Services: `web`, `worker`, `postgres`, `redis` (plus dev `frontend` watcher). |

### Epic Dependency & Delivery Graph

```mermaid
flowchart LR
    E1["E1: Foundation, Tooling & Docker"]
    E2["E2: Core Solver Engine & CLI"]
    E3["E3: Persistence, Cache & Async Tasks"]
    E4["E4: Interactive Solver & Killer UI"]
    E5["E5: Play Mode, Daily, Sharing & Accounts"]
    E6["E6: Public API, Variants & OCR"]
    E7["E7: A11y, Security, Observability & Docs"]

    E1 --> E2
    E1 --> E3
    E1 --> E4
    E2 --> E3
    E2 --> E4
    E3 --> E4
    E4 --> E5
    E3 --> E5
    E2 --> E6
    E3 --> E6
    E4 --> E6
    E4 --> E7
    E5 --> E7
    E6 --> E7
```

### Recommended Milestone Grouping
- **Milestone 1 — MVP Classic & Killer Solver**: `E1`, `E2` (`T1–T5`, `T7`), `E3` (`T1–T4`), `E4` (`T1–T6`)
- **Milestone 2 — Playable Platform & Daily Challenges**: `E2-T6`, `E5` (`T1–T5`), `E7` (`T1–T2`)
- **Milestone 3 — Ecosystem, Variants & Production Launch**: `E6` (`T1–T3`), `E7` (`T3–T4`)

---

## 3. Recommended GitHub Labels

The repository already has GitHub's default labels (`accessibility`, `bug`, `documentation`, `duplicate`, `enhancement`, `good first issue`, `help wanted`, `invalid`, `question`, `wontfix`). Add the following structured labels for issue triage and filtering:

| Category | Label | Color | Description |
| --- | --- | --- | --- |
| **Type** | `type:epic` | `#3E4B9E` | High-level tracking epic grouping scoped subtasks |
| **Type** | `type:feature` | `#0E8A16` | New user-facing or engine capability |
| **Type** | `type:chore` | `#C5DEF5` | Tooling, scaffolding, CI/CD, or maintenance |
| **Type** | `type:security` | `#B60205` | Security hardening, CSP, rate limiting, or auth |
| **Type** | `type:perf` | `#FBCA04` | Performance optimization, caching, or benchmarks |
| **Area** | `area:solver` | `#5319E7` | Pure-Python Sudoku & Killer Sudoku engine/CLI |
| **Area** | `area:backend` | `#1D76DB` | Django 6.0 views, models, tasks, PostgreSQL, Redis |
| **Area** | `area:frontend` | `#006B75` | TypeScript 7.0, Tailwind CSS, Vite/esbuild, templates |
| **Area** | `area:infra` | `#D93F0B` | Docker, Docker Compose, CI/CD, observability |
| **Area** | `area:api` | `#0052CC` | Versioned JSON REST API & OpenAPI schema |
| **Priority** | `priority:p0` | `#B60205` | Critical path / MVP blocker |
| **Priority** | `priority:p1` | `#D93F0B` | Core platform feature |
| **Priority** | `priority:p2` | `#FBCA04` | Recommended value-add / post-MVP |
| **Size** | `size:s` | `#C2E0C6` | Small (~0.5–1 day) |
| **Size** | `size:m` | `#FEF2C0` | Medium (~1–2 days) |
| **Size** | `size:l` | `#F9D0C4` | Large (~2–3 days; split if larger) |
| **Existing** | `accessibility` | `#F143AB` | *(Already exists)* WCAG / ARIA / keyboard support |
| **Existing** | `documentation` | `#0075CA` | *(Already exists)* Docs, ADRs, runbooks |

---

## 4. Global Definition of Done (DoD)

> [!IMPORTANT]
> Every subtask PR **must** satisfy every applicable item below before its GitHub issue can be closed.

- **Code Quality & Static Analysis**
  - `uv run ruff check .` and `uv run ruff format --check .` pass with zero warnings/errors.
  - `uv run ty check` passes cleanly under strict configuration with zero unannotated public interfaces.
  - Frontend changes pass TypeScript 7.0 strict type checking (`tsc --noEmit`), linting, and production bundle compilation cleanly.
- **Engineering & Security Conventions**
  - **Docstrings everywhere**: Every module, class, method, and function—**including all unit tests**—includes a clear Google-style docstring (enforced by Ruff `D` rules with no `tests/**` exemption on `D103`).
  - **Operational logging**: Uses Python's `logging` module (`logger = logging.getLogger(__name__)`) with meaningful context; zero bare `print()` statements in application code (enforced by Ruff `T20`).
  - **Cryptographic randomness**: Uses Python's `secrets` module for all slugs, share links, job tokens, API keys, and security-sensitive identifiers—never `random` (enforced by Ruff `S311`).
  - **Strict CSP compliance**: No inline `<script>` or `<style>` blocks without Django 6.0 `csp_nonce`, no `unsafe-inline` or `unsafe-eval` in production templates or bundled assets.
- **Testing & Verification**
  - Unit tests are written alongside all new code using `pytest-django` (and Vitest for TypeScript logic), covering happy paths, boundary conditions, and error states.
  - All tests pass in CI (`uv run pytest`) with minimum **90% coverage** on `sudoku_engine` and **85% coverage** on Django apps.
  - Background task code is tested against Django's `ImmediateBackend` / `DummyBackend` and verified for JSON-serializable arguments and idempotency.
- **Container & Documentation Parity**
  - Migrations (if any) are generated, reversible where practical, and tested cleanly against PostgreSQL.
  - Docker local dev (`compose.yaml`) builds and runs cleanly if dependencies, settings, or static build steps changed.
  - Relevant docstrings, README/ADR notes, and issue checkboxes are updated before merge.

---

## 5. Epics & Scoped GitHub Issues

---

### Epic 1 (`E1`): Repository Foundation, Engineering Standards & Containerized Runtime

- **Labels**: `type:epic`, `area:infra`, `priority:p0`
- **Goal**: Establish a reproducible Python 3.14 + Django 6.0 + TypeScript 7.0 + Tailwind CSS + PostgreSQL + Redis engineering baseline with automated quality gates and multi-stage Docker parity before feature work begins.
- **Exit Criteria**: A contributor can clone the repo, run `docker compose up`, execute `ruff`, `ty`, `pytest`, and frontend type-checking/builds with zero errors, and see a live Django 6.0 health page protected by native CSP headers with an active external background worker.

---

#### `E1-T1`: Initialize Python 3.14 + `uv` Project & Enforce `ruff`, `ty`, and `pytest-django` Standards
- **Labels**: `type:chore`, `area:infra`, `priority:p0`, `size:s`
- **Depends on**: None
- **Description**:
  Set up `pyproject.toml` and `uv.lock` pinned to Python 3.14 with separated dependency groups (`dev`, `test`) and strict configuration for `ruff`, `ty`, and `pytest-django`. Configure Ruff rules so project coding conventions are enforced mechanically rather than only in code review.
- **Technical Notes**:
  - Enable Ruff rule groups: `E`, `F`, `I`, `UP`, `B`, `SIM`, `D` (Google docstring convention—do **not** exempt `tests/**` from `D103` so all unit tests require docstrings), `T20` (forbid `print` in favor of `logging`), `S` (Bandit security checks, including `S311` to prevent `random` misuse for tokens/slugs; selectively allow `S101` `assert` in `tests/**`).
  - Configure `[tool.ty]` targeting Python 3.14 with strict error reporting.
  - Configure `[tool.pytest.ini_options]` with `DJANGO_SETTINGS_MODULE`, `--strict-markers`, and `pytest-cov`.
  - Update [.gitignore](../.gitignore) to keep `uv.lock` tracked while ignoring frontend build artifacts (`node_modules/`, `staticfiles/`, `assets/dist/`).
- **Acceptance Criteria**:
  - [ ] `pyproject.toml` specifies `requires-python = ">=3.14,<3.15"` and commits `uv.lock`.
  - [ ] `uv run ruff check .` fails if a function or unit test is missing a docstring, uses `print()`, or uses `random` inappropriately.
  - [ ] `uv run ty check` runs cleanly against the initial package layout (`src/sudoku_engine`, `src/config`, `tests`).
  - [ ] `uv run pytest` executes a documented smoke test and reports coverage.

---

#### `E1-T2`: Scaffold Django 6.0 Project with PostgreSQL, Redis, Structured Logging & Settings Split
- **Labels**: `type:chore`, `area:backend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T1`
- **Description**:
  Create the Django 6.0 project structure (`config/` settings package with `base.py`, `local.py`, `test.py`, `prod.py`) wired to PostgreSQL (`psycopg` v3), Redis cache (`django.core.cache.backends.redis.RedisCache`), and centralized Python `logging` configuration.
- **Technical Notes**:
  - Validate environment variables cleanly at startup (e.g., `DATABASE_URL`, `REDIS_URL`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`).
  - Configure `LOGGING` dictConfig in `settings/base.py` using structured key-value / JSON formatting for operational logs, with app-specific loggers (`sudoku_engine`, `puzzles`, `tasks`).
  - Add `/healthz/` (liveness) and `/readyz/` (verifies PostgreSQL + Redis connectivity) endpoints.
  - Keep `config/urls.py` modular for future apps (`puzzles`, `accounts`, `api`).
- **Acceptance Criteria**:
  - [ ] Django 6.0 boots cleanly against PostgreSQL and Redis via environment variables.
  - [ ] `GET /healthz/` returns HTTP 200; `GET /readyz/` returns HTTP 200 when Postgres & Redis are reachable and HTTP 503 with structured error logs when either fails.
  - [ ] Unit tests with full docstrings verify settings loading, Redis cache round-trip, and health/readiness endpoints.

---

#### `E1-T3`: Configure Django 6.0 Native CSP Middleware, Nonce Context Processor & Violation Endpoint
- **Labels**: `type:security`, `area:backend`, `priority:p0`, `size:s`
- **Depends on**: `E1-T2`
- **Description**:
  Enable Django 6.0's built-in Content Security Policy stack (`django.middleware.csp.ContentSecurityPolicyMiddleware`, `django.template.context_processors.csp`, and `django.utils.csp.CSP`) with a strict default policy and optional report-only rollout support.
- **Technical Notes**:
  - Configure `SECURE_CSP` using `CSP.SELF`, `CSP.NONCE`, and `CSP.NONE` (`default-src: [CSP.SELF]`, `script-src: [CSP.SELF, CSP.NONCE]`, `style-src: [CSP.SELF, CSP.NONCE]`, `img-src: [CSP.SELF, "data:"]`, `object-src: [CSP.NONE]`, `base-uri: [CSP.SELF]`, `frame-ancestors: [CSP.NONE]`, `form-action: [CSP.SELF]`).
  - Provide an env-toggleable `SECURE_CSP_REPORT_ONLY` policy and a rate-limited `/csp-report/` POST endpoint that logs violations via Python's `logging` module (sanitizing payloads to prevent log injection).
  - Document Vite dev-server HMR CSP overrides exclusively in `settings/local.py` (never in `prod.py`).
- **Acceptance Criteria**:
  - [ ] All HTML responses include a strict `Content-Security-Policy` header with a unique per-request cryptographic nonce.
  - [ ] `csp_nonce` is available in Django templates via `django.template.context_processors.csp`.
  - [ ] `POST /csp-report/` validates JSON content, logs structured violation events via `logging`, and returns HTTP 204.
  - [ ] Unit tests verify CSP headers, nonce rotation across requests, and violation report logging.

---

#### `E1-T4`: Configure Django 6.0 Background Tasks Framework (`django.tasks`) with External Worker
- **Labels**: `type:chore`, `area:backend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T2`
- **Description**:
  Configure Django 6.0's native `django.tasks` framework with named queues (`default`, `solver`, `generator`) backed by an external Redis/RQ worker (`django-tasks-rq`) in local/production environments and built-in `ImmediateBackend` / `DummyBackend` in test environments.
- **Technical Notes**:
  - Define `TASKS` in `settings/base.py` using `django_tasks_rq.RQBackend` (mapped to `RQ_QUEUES` pointing at Redis) and override to `django.tasks.backends.immediate.ImmediateBackend` (or `DummyBackend` per-test via `@override_settings`) in `settings/test.py`.
  - Create a documented `ping_worker` diagnostic `@task` that logs task ID, queue name, and execution duration using `logging`.
  - Document and implement a reusable `enqueue_on_commit` helper wrapping `transaction.on_commit(...)` so database-backed tasks never race uncommitted transactions.
- **Acceptance Criteria**:
  - [ ] Enqueuing a `@task` from a Django view or management command executes asynchronously in the external `rqworker` process and records a retrievable `TaskResult`.
  - [ ] Invalid queue names raise `InvalidTask` as expected by Django 6.0.
  - [ ] Unit tests verify task enqueueing, `DummyBackend` inspection, `ImmediateBackend` execution, and `on_commit` behavior.

---

#### `E1-T5`: Set Up TypeScript 7.0, Tailwind CSS v4 & Vite/esbuild Django Static Asset Pipeline
- **Labels**: `type:chore`, `area:frontend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T2`, `E1-T3`
- **Description**:
  Establish the frontend toolchain using TypeScript 7.0, Tailwind CSS, and **Vite** (recommended; ADR documented vs. esbuild) compiling hashed JS/CSS bundles and a build manifest into Django's static files pipeline.
- **Technical Notes**:
  - Add `frontend/` workspace with `package.json`, `tsconfig.json` (TypeScript 7.0 strict defaults, `noUncheckedIndexedAccess: true`), Tailwind CSS config, Vite config (`build.manifest = true`, output to `src/static_build/`), and Vitest for TS unit tests.
  - Implement a small, strictly typed Django template tag library (`{% vite_asset 'src/main.ts' %}`) that reads `manifest.json` in production (`ManifestStaticFilesStorage` + WhiteNoise) and points to the Vite dev server in local `DEBUG` mode, attaching `nonce="{{ csp_nonce }}"` where required.
  - Verify zero inline scripts/styles are emitted in production builds so strict CSP passes cleanly.
- **Acceptance Criteria**:
  - [ ] `npm run typecheck` runs TypeScript 7.0 (`tsc --noEmit`) with zero errors.
  - [ ] `npm run build` outputs hashed JS/CSS assets + `manifest.json` collected cleanly by `python manage.py collectstatic`.
  - [ ] Base template renders bundled Tailwind styles and executes a TypeScript 7.0 entry module with zero browser CSP violations.
  - [ ] Unit tests cover the Django manifest loader/template tag (missing manifest, dev vs. prod mode, nonce attributes) and a starter Vitest spec.

---

#### `E1-T6`: Build Multi-Stage Dockerfile & Docker Compose Stack (Local Dev & Production)
- **Labels**: `type:chore`, `area:infra`, `priority:p0`, `size:m`
- **Depends on**: `E1-T4`, `E1-T5`
- **Description**:
  Author a hardened multi-stage `Dockerfile` and Docker Compose configurations (`compose.yaml`, `compose.override.yaml` for local development, `compose.prod.yaml` for production parity) running Django web, external RQ task worker, PostgreSQL, and Redis.
- **Technical Notes**:
  - `Dockerfile` stages:
    1. `frontend-builder` (Node 22 + TS 7.0 + Tailwind + Vite build).
    2. `python-builder` (`python:3.14-slim` + `uv` binary + `uv sync --frozen --no-dev` with BuildKit cache mounts).
    3. `runtime` (`python:3.14-slim`, non-root UID/GID user, copied `.venv`, app source, built staticfiles + `collectstatic`, Gunicorn/Uvicorn entrypoint, Docker `HEALTHCHECK`).
  - `compose.yaml` defines `web`, `worker` (running `rqworker default solver generator`), `postgres` (with persistent volume + `pg_isready` healthcheck), and `redis` (with `redis-cli ping` healthcheck).
  - `compose.override.yaml` mounts source directories for live reload and adds an optional `frontend` Vite watcher service.
- **Acceptance Criteria**:
  - [ ] `docker compose up --build` starts `web`, `worker`, `postgres`, and `redis` with all services reporting `healthy`.
  - [ ] Production target image runs as a non-root user, contains no `dev` dependencies or Node runtime, and serves static assets via WhiteNoise.
  - [ ] Enqueuing the diagnostic task from `web` executes cleanly in the `worker` container and logs completion.
  - [ ] Include an automated smoke test script / documented verification steps.

---

#### `E1-T7`: Set Up GitHub Actions CI Pipeline & Issue/PR Governance Templates
- **Labels**: `type:chore`, `area:infra`, `priority:p0`, `size:s`
- **Depends on**: `E1-T6`
- **Description**:
  Create GitHub Actions workflows enforcing every engineering standard on pull requests and pushes to `main`, alongside `.github/ISSUE_TEMPLATE/` and `PULL_REQUEST_TEMPLATE.md` reflecting the Global DoD.
- **Technical Notes**:
  - Parallel CI jobs: `python-lint-and-types` (`ruff check`, `ruff format --check`, `ty check`), `python-tests` (`pytest` with Postgres & Redis service containers + coverage threshold), `frontend-check` (`tsc --noEmit`, lint, Vitest, production Vite build), and `docker-build` (multi-stage build verification).
  - Cache `uv` and `npm` dependencies for fast feedback (<3 min target).
- **Acceptance Criteria**:
  - [ ] All CI jobs run on PRs targeting `main` and fail if docstrings, types, formatting, tests, coverage thresholds, or Docker build break.
  - [ ] `.github/PULL_REQUEST_TEMPLATE.md` embeds the Global DoD checklist.
  - [ ] Issue templates exist for Feature, Bug, and Epic tracking.

---

### Epic 2 (`E2`): Pure-Python Sudoku & Killer Sudoku Core Solver Engine

- **Labels**: `type:epic`, `area:solver`, `priority:p0`
- **Goal**: Build a zero-Django, strictly typed, thoroughly benchmarked Python 3.14 solver engine (`sudoku_engine`) supporting Classic Sudoku, Killer Sudoku, uniqueness verification, human-style step-by-step explanations, difficulty grading, puzzle generation, and a standalone CLI.
- **Exit Criteria**: The engine solves standard and hard Classic & Killer Sudoku puzzles deterministically within budgeted time limits, produces verified human-logic explanation steps, generates guaranteed-unique puzzles, and achieves ≥90% unit test coverage.

---

#### `E2-T1`: Define Immutable Domain Models, Killer Cage Validation & Canonical Fingerprinting
- **Labels**: `type:feature`, `area:solver`, `priority:p0`, `size:m`
- **Depends on**: `E1-T1`
- **Description**:
  Design the core immutable data structures (`CellCoord`, `KillerCage`, `SudokuPuzzle`, `SolveResult`, `ValidationError`) and canonical serialization/hashing utilities in `src/sudoku_engine/models.py` and `validation.py`.
- **Technical Notes**:
  - Use `dataclass(frozen=True, slots=True)` and `StrEnum` (`PuzzleVariant`, `SolveStatus`).
  - Classic validation: 9×9 dimensions, values in `0..9`, no duplicate givens in any row, column, or 3×3 box.
  - Killer validation:
    - Cage sizes `1..9`, target sums within mathematically feasible range for size `k` ($\sum_{i=1}^k i$ to $\sum_{i=1}^k (10-i)$).
    - Cells within each cage are orthogonally contiguous (BFS/DFS connectivity check).
    - No overlapping cells across cages; optional strict full-board partition check (all 81 cells covered and total sum = `405`, while also supporting partial-cage Killer variants if explicitly flagged!).
    - Any pre-filled givens inside a cage do not repeat and do not exceed the cage sum.
  - Canonical SHA-256 fingerprint: normalize cage ordering (sorted by top-left cell coordinate) + givens grid so identical puzzles always hash identically for Redis caching and deduplication.
- **Acceptance Criteria**:
  - [ ] Domain models pass strict `ty check` with zero `Any` types.
  - [ ] Validator catches disconnected cages, overlapping cells, impossible cage sums (e.g., 2-cell sum 18 or 2), duplicate givens in cages, and sum != 405 on full-partition Killer puzzles.
  - [ ] Canonical hash produces identical digests regardless of input cage ordering.
  - [ ] Unit tests (with docstrings) cover valid grids, partial-given Killer puzzles, and every invalid edge case.

---

#### `E2-T2`: Implement Classic Sudoku Exact Solver & Multi-Solution Uniqueness Counter
- **Labels**: `type:feature`, `area:solver`, `priority:p0`, `size:m`
- **Depends on**: `E2-T1`
- **Description**:
  Implement a high-performance Classic Sudoku solver using bitmask candidate sets, constraint propagation (naked/hidden singles), and Minimum Remaining Values (MRV) backtracking (or Algorithm X / DLX), supporting early termination after finding up to `max_solutions` (default `2` for uniqueness checks).
- **Technical Notes**:
  - Represent cell candidates as 9-bit integers (`0b111111111`) for O(1) elimination and `int.bit_count()` MRV selection.
  - Support a configurable node/time budget (`timeout_seconds`, `max_nodes`) raising/returning a structured `TIMEOUT` status instead of hanging.
  - Emit structured `logging` metrics at `DEBUG` level (elapsed ms, backtracks, propagation steps).
  - Return exact `SolveStatus`: `SOLVED_UNIQUE`, `SOLVED_MULTIPLE` (with up to 2 distinct solution grids), `UNSOLVABLE`, `TIMEOUT`.
- **Acceptance Criteria**:
  - [ ] Solves empty, easy, hard, and notorious 17-clue/Arto-Inkala-class puzzles accurately and within target latency (<50 ms for typical hard puzzles).
  - [ ] Accurately distinguishes 0, 1, and ≥2 solutions.
  - [ ] Enforces timeout/node limits cleanly without leaking state.
  - [ ] Comprehensive unit tests validate correctness against known solved/unsolvable/multi-solution fixtures.

---

#### `E2-T3`: Implement Killer Sudoku Constraint Engine & Cage Combination Pruning
- **Labels**: `type:feature`, `area:solver`, `priority:p0`, `size:l`
- **Depends on**: `E2-T2`
- **Description**:
  Extend the bitmask solver with full Killer Sudoku arithmetic and uniqueness constraints: precomputed cage digit-combination tables, dynamic candidate pruning per cage, and Rule-of-45 (Innies/Outies) deduction propagation.
- **Technical Notes**:
  - Precompute a lookup table mapping `(cage_size, target_sum) -> tuple[int, ...]` of valid 9-bit digit-combination masks (all subsets of `{1..9}` of size `k` summing to `target_sum` with distinct digits).
  - During propagation:
    - Intersect each cage cell's candidates with the union of feasible combinations consistent with already placed/eliminated digits in the cage.
    - Enforce distinct digits inside each cage (even across house boundaries!).
    - Derive implicit **Innie/Outie** virtual cages for any row, column, 3×3 box, or contiguous band/chute where remaining cells outside/inside complete cages yield a small `1..3` cell residual sum against multiples of `45`.
  - Support hybrid Killer puzzles (0 givens or partial givens + cages) and full uniqueness checking (`max_solutions=2`).
- **Acceptance Criteria**:
  - [ ] Solves zero-given full Killer Sudoku puzzles (Easy through Expert) accurately and verifies uniqueness.
  - [ ] Cage combination lookup utility is exposed as a clean public function (reused by the UI Combination Calculator in `E4-T6`).
  - [ ] Rule-of-45 / Innie-Outie pruning measurably reduces search nodes on benchmark Killer puzzles (verified in tests).
  - [ ] Unit tests cover single-cell cages, cross-box cages, partial-given Killer puzzles, unsolvable sum conflicts, and multi-solution Killer puzzles.

---

#### `E2-T4`: Build Human-Style Logical Technique Solver & Step-by-Step Explanation Trace
- **Labels**: `type:feature`, `area:solver`, `priority:p1`, `size:l`
- **Depends on**: `E2-T3`
- **Description**:
  Implement a dedicated human-technique solver that solves puzzles step-by-step in order of technique difficulty, emitting structured `SolveStep` records that power the interactive "Next Hint" and "Step-by-Step Walkthrough" UI.
- **Technical Notes**:
  - Define immutable `SolveStep` dataclass: `technique: TechniqueName`, `difficulty_weight: int`, `placements: tuple[CellPlacement, ...]`, `eliminations: tuple[CandidateElimination, ...]`, `highlight_cells`, `highlight_cages`, and human-readable `explanation: str`.
  - Classic techniques (ordered easiest → hardest):
    1. Naked Single, Hidden Single (row/col/box)
    2. Locked Candidates (Pointing Pairs/Triples & Box-Line Reduction)
    3. Naked Pairs/Triples & Hidden Pairs/Triples
    4. X-Wing (and optional Swordfish / XY-Wing)
  - Killer-specific techniques:
    1. Single-Cell Cage Placement & Last-Cell-in-Cage Completion
    2. Unique Cage Combination Candidate Restriction (e.g., 2-cell sum `3` → `{1, 2}`, 2-cell sum `17` → `{8, 9}`)
    3. Rule of 45 (Single Innie / Single Outie / Multi-House 45n difference)
    4. Cage Splitting & Naked Subset Inside Cage
  - Fallback gracefully to exact backtracking (`TECHNIQUE_FALLBACK_SEARCH`) if a puzzle exceeds implemented human techniques, clearly marking that step.
- **Acceptance Criteria**:
  - [ ] Every emitted `SolveStep` is strictly valid: replaying all steps from the initial state yields a valid solved board matching the exact solver.
  - [ ] `get_next_hint(puzzle)` returns the single easiest applicable logical step without revealing later placements.
  - [ ] Each technique has dedicated unit tests with minimal synthetic puzzles proving correct detection, cell/cage highlights, and explanation text.

---

#### `E2-T5`: Implement Difficulty Grader & Solver Telemetry
- **Labels**: `type:feature`, `area:solver`, `priority:p1`, `size:s`
- **Depends on**: `E2-T4`
- **Description**:
  Implement a deterministic difficulty grading engine that scores Classic and Killer puzzles into human-meaningful tiers (`EASY`, `MEDIUM`, `HARD`, `EXPERT`, `DIABOLICAL`) based on the techniques required, branching factor, and solver telemetry.
- **Technical Notes**:
  - Compute numeric score from max technique tier required + weighted sum of technique applications + fallback search depth (if any).
  - Return a `DifficultyReport` (`tier`, `score`, `technique_counts`, `required_backtracking`, `elapsed_ms`).
  - Log grading summaries via `logging` at `INFO`/`DEBUG`.
- **Acceptance Criteria**:
  - [ ] Known easy, medium, hard, and diabolical Classic and Killer fixtures classify into their expected difficulty tiers deterministically.
  - [ ] Unsolvable or non-unique puzzles raise a typed domain exception (`NonUniquePuzzleError` / `UnsolvablePuzzleError`).
  - [ ] Unit tests verify scoring monotonicity, tier boundaries, and error handling.

---

#### `E2-T6`: Implement Unique Puzzle Generator for Classic & Killer Sudoku
- **Labels**: `type:feature`, `area:solver`, `priority:p1`, `size:l`
- **Depends on**: `E2-T5`
- **Description**:
  Build a generator producing valid, guaranteed-unique Classic and Killer Sudoku puzzles targeting requested difficulty tiers, supporting both unpredictable generation (via `secrets.SystemRandom`) and optional reproducible seeds for testing/daily scheduling.
- **Technical Notes**:
  - **Classic generator**: Generate a complete valid grid → iteratively remove clues (optionally preserving 180° rotational symmetry) while asserting uniqueness (`count_solutions == 1`) → grade difficulty and match requested tier.
  - **Killer generator**: Generate a complete valid grid → partition all 81 cells into orthogonally contiguous random-walk cages (sizes `2..5`, respecting no repeated digits per cage, capped 1-cell cages for Easy tier) → verify unique solution with 0 givens (or minimal givens for Easy tier) → grade difficulty.
  - Note on randomness convention: default to `secrets.SystemRandom` for unpredictable generation; allow explicit `seed: int | None` strictly for deterministic unit tests and reproducible daily-challenge verification (documented explicitly so no `S311` violation occurs).
- **Acceptance Criteria**:
  - [ ] Generates valid Classic puzzles across `EASY`, `MEDIUM`, `HARD`, and `EXPERT` tiers with verified unique solutions.
  - [ ] Generates valid 0-given (and optional low-given Easy) Killer Sudoku puzzles with contiguous cages summing to `405` and verified unique solutions.
  - [ ] Respects attempt/time budgets cleanly and logs generation metrics via `logging`.
  - [ ] Unit tests verify generated puzzles pass `E2-T1` validation, `E2-T2`/`E2-T3` uniqueness checks, and tier targeting.

---

#### `E2-T7`: Build Standalone Python CLI (`sudoku-solve`) & Benchmark Regression Suite
- **Labels**: `type:feature`, `area:solver`, `priority:p0`, `size:s`
- **Depends on**: `E2-T3`, `E2-T5`
- **Description**:
  Expose the pure-Python engine as an installable console entry point (`sudoku-solve` in `pyproject.toml`) supporting Classic strings, Killer JSON files, step-by-step output, and difficulty grading, accompanied by a benchmark regression suite.
- **Technical Notes**:
  - Subcommands via `argparse`: `solve`, `validate`, `hint`, `combinations`, `generate`.
  - Output formats: ASCII pretty grid (with cage borders/sums), 81-char string, or JSON.
  - Use `logging` for diagnostics (`--verbose`) and clean `sys.stdout` writes for structured CLI output (keeping zero stray `print()` calls in library modules).
  - Add `tests/benchmarks/` with Classic and Killer regression corpora asserting solve correctness and latency budgets.
- **Acceptance Criteria**:
  - [ ] `uv run sudoku-solve solve <81-char>` and `uv run sudoku-solve solve --killer puzzle.json` return accurate solutions and proper exit codes (`0` solved, `1` invalid/unsolvable, `2` timeout).
  - [ ] `uv run sudoku-solve combinations --sum 15 --size 3 --exclude 9` outputs exact digit combinations.
  - [ ] Unit tests test every CLI subcommand, flag, JSON output mode, and error exit code.

---

### Epic 3 (`E3`): Persistence Layer, Caching & Async Solve/Generation Workflows

- **Labels**: `type:epic`, `area:backend`, `priority:p0`
- **Goal**: Connect the pure-Python engine to PostgreSQL, Redis, and Django 6.0's Background Tasks framework so heavy Killer solves, puzzle generation, and shareable puzzle records run reliably without blocking web workers.
- **Exit Criteria**: Puzzles, Killer cages, and async solve jobs persist cleanly in PostgreSQL; repeat solves hit Redis/DB cache in milliseconds; heavy jobs offload cleanly to external RQ workers; expensive endpoints are rate-limited via Redis.

---

#### `E3-T1`: Design PostgreSQL Models for Puzzles, Killer Cages, Solve Jobs & Step Traces
- **Labels**: `type:feature`, `area:backend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T2`, `E2-T1`
- **Description**:
  Create the `puzzles` Django app and PostgreSQL models (`Puzzle`, `SolveJob`, `DailyChallenge`) with indexed canonical hashes, `secrets`-generated public slugs, and JSONB constraint storage.
- **Technical Notes**:
  - `Puzzle`: `slug` (unique, generated via `secrets.token_urlsafe(8)` with collision retry), `variant` (`classic`, `killer`, etc.), `canonical_hash` (SHA-256 indexed), `givens` (81-char string), `cages_json` (PostgreSQL `JSONField` storing validated Killer cages), `solution` (nullable 81-char string), `solution_status`, `difficulty_tier`, `difficulty_score`, `steps_json` (cached human-logic trace), `created_at`, `created_by` (nullable FK to User for anonymous-first support).
  - `SolveJob`: `job_token` (unique via `secrets.token_urlsafe(16)`), `puzzle` FK, `task_id` (Django 6.0 `TaskResult.id`), `mode` (`solve`, `steps`, `uniqueness`), `status` (`pending`, `running`, `succeeded`, `failed`, `timeout`), `error_message`, `duration_ms`, timestamps.
  - Register clean Django Admin views for operational inspection (read-only JSON formatting, filters by variant/status/difficulty).
- **Acceptance Criteria**:
  - [ ] Migrations apply and reverse cleanly on PostgreSQL.
  - [ ] Model validation enforces domain invariants and generates slugs/tokens exclusively via `secrets`.
  - [ ] Querying by `canonical_hash` and `slug` uses database indexes (verified via schema/migration).
  - [ ] `pytest-django` unit tests verify model constraints, slug uniqueness, collision handling, and admin registration.

---

#### `E3-T2`: Implement Redis Caching Layer & Canonical Solution Deduplication Service
- **Labels**: `type:perf`, `area:backend`, `priority:p0`, `size:s`
- **Depends on**: `E3-T1`, `E2-T3`
- **Description**:
  Build a service layer (`puzzles/services/solver_service.py`) that deduplicates identical Classic and Killer puzzle submissions via their canonical SHA-256 hash, caching solved results and step traces in Redis and PostgreSQL.
- **Technical Notes**:
  - Lookup order: Redis cache (`puzzle:solve:v1:<hash>`) → PostgreSQL `Puzzle` table → compute (fast sync budget e.g. ≤150 ms for simple Classic/Killer puzzles, or handoff to async `SolveJob` if exceeding budget / explicitly requested).
  - Include version prefix in cache keys so solver algorithm improvements invalidate stale traces cleanly.
  - Log cache hits, misses, and fast-path vs. async handoff decisions via `logging`.
- **Acceptance Criteria**:
  - [ ] Submitting two equivalent Killer puzzles with differently ordered cage arrays hits the same canonical cache entry.
  - [ ] Cache failures (simulated Redis outage) degrade gracefully to PostgreSQL + compute while logging a structured warning.
  - [ ] Unit tests verify cache hit/miss paths, versioned key isolation, and graceful Redis degradation.

---

#### `E3-T3`: Implement Django 6.0 Background Tasks for Heavy Solves, Uniqueness Checks & Pool Generation
- **Labels**: `type:feature`, `area:backend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T4`, `E3-T2`, `E2-T6`
- **Description**:
  Implement Django 6.0 `@task` functions running on dedicated queues (`solver`, `generator`) to handle expensive Killer solves, step-trace generation, and pre-warming pools of generated puzzles.
- **Technical Notes**:
  - `@task(queue_name="solver")` `solve_puzzle_task(solve_job_id: int)` — idempotent (exits early if already terminal), updates `SolveJob` and `Puzzle` atomically, enforces hard solver timeout, logs duration & outcome.
  - `@task(queue_name="generator")` `replenish_puzzle_pool_task(variant: str, difficulty: str, target_count: int)` — maintains a ready-to-play buffer of pre-generated Classic & Killer puzzles in PostgreSQL so "New Puzzle" clicks are instant.
  - Always enqueue DB-dependent tasks inside `transaction.on_commit(...)` and pass only JSON-serializable primitive IDs/strings per Django 6.0 `django.tasks` requirements.
- **Acceptance Criteria**:
  - [ ] `solve_puzzle_task` transitions `SolveJob` through `pending -> running -> succeeded | failed | timeout` and persists solution + steps cleanly.
  - [ ] Re-running an already completed `solve_puzzle_task` is a safe no-op (idempotent).
  - [ ] `replenish_puzzle_pool_task` generates unique puzzles up to `target_count` without creating duplicates.
  - [ ] Unit tests using `ImmediateBackend` and `DummyBackend` verify enqueueing, `on_commit` safety, timeout handling, and idempotency.

---

#### `E3-T4`: Build Redis-Backed Rate Limiting & Input Abuse Protection
- **Labels**: `type:security`, `area:backend`, `priority:p0`, `size:s`
- **Depends on**: `E1-T2`, `E3-T3`
- **Description**:
  Protect solver, generator, and job-creation endpoints from CPU/worker exhaustion using a Redis-backed sliding-window rate limiter and strict payload validation guards.
- **Technical Notes**:
  - Enforce configurable per-IP / per-session limits (e.g., 30 solves/min, 5 heavy async jobs/min, max concurrent pending jobs per client).
  - Reject oversized JSON payloads (max 64 KB) and malformed grids before hitting the solver or task queue.
  - Return HTTP `429 Too Many Requests` with `Retry-After` header (and an HTML partial banner for HTMX/fetch partial requests, or JSON error for API endpoints).
  - Log rate-limit triggers via `logging` at `WARNING` level.
- **Acceptance Criteria**:
  - [ ] Exceeding configured rate limits returns HTTP 429 with `Retry-After` and does not enqueue additional background tasks.
  - [ ] Oversized or malformed payloads fail fast with HTTP 400/413 before entering the solver.
  - [ ] Unit tests verify window expiration, concurrent job caps, partial vs. JSON error responses, and structured warning logs.

---

### Epic 4 (`E4`): Interactive Web UI — Classic & Killer Sudoku Solver Workspace

- **Labels**: `type:epic`, `area:frontend`, `priority:p0`
- **Goal**: Build an intuitive, responsive, CSP-strict web interface combining Django 6.0 server-rendered **Template Partials** with crisp **TypeScript 7.0 + Tailwind CSS** grid and Killer cage interactions.
- **Exit Criteria**: Users can enter Classic or draw Killer Sudoku puzzles on desktop and mobile, solve them synchronously or asynchronously with live status updates, inspect step-by-step human hints, and use the Killer cage combination calculator—all with zero CSP errors.

---

#### `E4-T1`: Create Base Layout, Theme System & Django 6.0 Template Partials Architecture
- **Labels**: `type:feature`, `area:frontend`, `priority:p0`, `size:m`
- **Depends on**: `E1-T3`, `E1-T5`
- **Description**:
  Build the responsive application shell (`templates/base.html`), navigation, dark/light theme switcher (CSP-safe via external TS module + Tailwind CSS variables), and reusable Django 6.0 Template Partial patterns (`{% partialdef %}` / `{% partial %}`).
- **Technical Notes**:
  - Establish a clean Django 6.0 partial convention: define co-located fragments inside page templates with `{% partialdef panel_name inline %}...{% endpartialdef %}` and render targeted updates from views via `render(request, "puzzles/workspace.html#panel_name", context)` when requests include a custom `X-Partial-Request` header.
  - Write a lightweight (<150 LOC) TypeScript 7.0 `partialSwap()` client utility (using `fetch` + CSRF cookie header + `DOMParser` / safe HTML fragment insertion) so partial updates work cleanly under strict CSP without requiring `unsafe-eval`.
  - Include toast notification partial and accessible header/footer navigation.
- **Acceptance Criteria**:
  - [ ] Full page loads and partial fragment requests (`template.html#partial_name`) render identically without duplicating template files.
  - [ ] Dark/light theme persists in `localStorage` and applies without inline `<script>` CSP violations.
  - [ ] Django view tests verify full HTML vs. partial fragment responses and CSRF enforcement on POST partials.

---

#### `E4-T2`: Build Interactive 9×9 Sudoku Grid Component in TypeScript 7.0
- **Labels**: `type:feature`, `area:frontend`, `priority:p0`, `size:l`
- **Depends on**: `E4-T1`
- **Description**:
  Implement the core 9×9 interactive Sudoku board controller in strict TypeScript 7.0 + Tailwind CSS supporting cell selection, keyboard navigation, touch keypad, conflict detection, pencil marks, and undo/redo history.
- **Technical Notes**:
  - Keyboard ergonomics: Arrow keys / WASD navigation, `1–9` entry, `Backspace`/`Delete`/`0` clear, `Shift`/`Ctrl` multi-cell selection, `Ctrl+Z`/`Ctrl+Y` undo/redo, `P` toggle pencil-mark mode (corner & center notes).
  - Visual polish: distinct styling for givens vs. user entries vs. solver-filled digits; subtle highlight for active row/column/box and matching digits; clear red conflict highlights on rule violations.
  - Keep board state in a pure, framework-free TypeScript store (`BoardState`) decoupled from DOM bindings for effortless Vitest unit testing.
- **Acceptance Criteria**:
  - [ ] All cell edits, multi-select operations, pencil marks, and undo/redo transitions are covered by Vitest unit tests.
  - [ ] Live client-side conflict highlights trigger immediately for row/column/box duplicates.
  - [ ] Mobile viewport (`375px` width) renders the full 9×9 board and number pad without horizontal scrolling.
  - [ ] Zero TypeScript 7.0 strict errors and zero CSP violations.

---

#### `E4-T3`: Build Interactive Killer Sudoku Cage Editor in TypeScript 7.0
- **Labels**: `type:feature`, `area:frontend`, `priority:p0`, `size:l`
- **Depends on**: `E4-T2`
- **Description**:
  Add Killer Sudoku mode to the grid component, allowing users to draw cages via pointer/touch drag or multi-select, assign target sums, visualize dashed inner cage borders and top-left sum badges, and get real-time cage integrity feedback.
- **Technical Notes**:
  - Render dashed inner cage perimeters cleanly (computed per-cell edge flags `top/right/bottom/left` against neighboring cells in the same cage) + colorblind-safe subtle pastel cage tints using graph 4-coloring so adjacent cages are visually distinct.
  - Auto-place the sum label in the top-most, left-most cell of each cage.
  - Live client validation bar: cells assigned (`N / 81`), total cage sum (`S / 405`), contiguous cage check, and duplicate-digit-in-cage highlighting.
  - Provide quick actions: "Assign Cage + Sum", "Delete Cage", "Auto-fill Remaining 1-Cell Cages", "Clear Cages", and sample Killer presets (Easy / Medium / Hard) for 1-click trying.
- **Acceptance Criteria**:
  - [ ] Users can click-and-drag (mouse or touch) or Shift+click cells to group contiguous cells into a cage and type its target sum.
  - [ ] Non-contiguous selections are rejected with clear inline feedback; splitting or deleting a cage cleanly updates borders and sum totals.
  - [ ] Graph-coloring assigns distinct tints to adjacent cages in deterministic TypeScript logic covered by Vitest tests.
  - [ ] Sample Killer presets load cleanly and serialize to the exact backend Killer JSON schema.

---

#### `E4-T4`: Wire Synchronous & Async Solve Workflow with Django 6.0 Template Partials
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p0`, `size:m`
- **Depends on**: `E3-T3`, `E3-T4`, `E4-T3`
- **Description**:
  Connect the Solver Workspace UI to Django views that validate Classic/Killer puzzles, run fast-path synchronous solves when under budget, or transparently enqueue a Django 6.0 background task and poll a Template Partial until completion.
- **Technical Notes**:
  - `POST /solve/`: Validates payload → checks Redis/DB cache → attempts bounded sync solve (e.g., 150 ms) → if finished, returns `puzzles/workspace.html#solve_result` immediately; if complex, creates `SolveJob`, enqueues `solve_puzzle_task` on `on_commit`, and returns `puzzles/workspace.html#job_pending` containing the `job_token`.
  - `GET /jobs/<job_token>/status/`: Returns `puzzles/workspace.html#job_pending` while `pending`/`running` (with gentle backoff polling in TS) or swaps in `puzzles/workspace.html#solve_result` once `succeeded`/`failed`/`timeout`.
  - Display clear badges for: **Unique Solution**, **Multiple Solutions Found** (with toggle to compare Solution 1 vs. Solution 2), **Unsolvable** (highlighting conflicting cells/cages), **Difficulty Tier**, and solve duration.
- **Acceptance Criteria**:
  - [ ] Fast Classic/Killer puzzles solve in a single round-trip and populate the board via Template Partial update.
  - [ ] Hard/slow Killer puzzles transition smoothly through an accessible loading indicator polled via `/jobs/<job_token>/status/` and render the solution upon worker completion.
  - [ ] Validation errors (e.g., cage sum mismatch, invalid givens) render inline via Template Partial without wiping user board input.
  - [ ] `pytest-django` tests cover sync fast-path, async handoff, status polling states, multi-solution rendering, and invalid payloads.

---

#### `E4-T5`: Build Step-by-Step Hint & Logic Walkthrough Viewer
- **Labels**: `type:feature`, `area:frontend`, `area:backend`, `priority:p1`, `size:m`
- **Depends on**: `E2-T4`, `E4-T4`
- **Description**:
  Build the interactive Hint & Walkthrough panel powered by `E2-T4`'s human-technique solver, letting users request a single non-spoiler logical hint or scrub step-by-step through the entire solution.
- **Technical Notes**:
  - **"Get Next Hint" (3-level progressive reveal)**:
    1. *Nudge*: Names the technique and highlights the relevant region/cage (e.g., "Look at Rule of 45 in Row 1").
    2. *Explain*: Reveals the full logical deduction text and eliminated candidates.
    3. *Apply*: Places the digit / removes candidates on the user's board.
  - **"Full Walkthrough"**: Step scrubber (`Prev`, `Next`, `Play/Pause`, jump to step `N`) rendered with Django 6.0 Template Partials (`#walkthrough_panel`) synchronized with TS grid highlights (`cause` cells in blue, `target` placement in green, `eliminated` candidates struck through in amber).
- **Acceptance Criteria**:
  - [ ] Clicking "Next Hint" works for both Classic and Killer puzzles and reveals progressive levels without leaking later cells.
  - [ ] Scrubbing forward and backward in the walkthrough accurately reconstructs board state and visual highlights at every step.
  - [ ] Unit tests verify hint endpoint responses, partial rendering, and TS step-state reconstruction.

---

#### `E4-T6`: Build Interactive Killer Cage Combination Calculator Widget
- **Labels**: `type:feature`, `area:frontend`, `area:backend`, `priority:p1`, `size:s`
- **Depends on**: `E2-T3`, `E4-T3`
- **Description**:
  Create a dedicated Killer Sudoku Combination Calculator available both as a collapsible side-drawer in the Solver/Play workspace and as a standalone SEO-friendly utility page (`/tools/killer-combinations/`).
- **Technical Notes**:
  - Inputs: Cage Size (`1–9`), Target Sum (`1–45`), **Must Include** digits, **Must Exclude** digits, and optional **Auto-sync with Selected Cage** (automatically pulls size, sum, and already-eliminated digits from the currently selected cage on the board!).
  - Render server-side initial HTML via Django 6.0 Template Partial (`#combination_list`) backed by `E2-T3`'s combination generator, enhanced with instant client-side TypeScript filtering so toggling digits feels instantaneous.
  - Clicking a combination crosses it out (scratchpad mode) to help human solvers rule out options.
- **Acceptance Criteria**:
  - [ ] Standalone `/tools/killer-combinations/` works cleanly even with server-rendered forms/partials and upgrades smoothly with TypeScript.
  - [ ] Selecting a cage on the Killer board auto-populates the drawer calculator with its size, sum, and known board constraints.
  - [ ] Unit tests verify combination math parity between Python backend and TypeScript client helper.

---

### Epic 5 (`E5`): Recommended Power Features — Play Mode, Daily Challenges, Sharing & Accounts

- **Labels**: `type:epic`, `area:backend`, `area:frontend`, `priority:p1`
- **Goal**: Transform the tool from a one-shot solver into a complete, sticky Sudoku & Killer Sudoku destination with playable puzzles, daily challenges, community-format import/export, printable sheets, and optional user accounts.
- **Exit Criteria**: Users can play generated Classic & Killer puzzles with timer/hints, import/export standard formats, share puzzles via `secrets`-generated slugs, print crisp grids, compete in Daily Challenges, and optionally save puzzles to an account.

---

#### `E5-T1`: Implement Playable Game Mode with Timer, Auto-Candidates & Mistake Modes
- **Labels**: `type:feature`, `area:frontend`, `priority:p1`, `size:m`
- **Depends on**: `E4-T3`, `E4-T5`
- **Description**:
  Add a dedicated **Play Mode** alongside Solver Mode where users can solve generated or imported Classic & Killer puzzles with a pauseable timer, optional auto-pencil-marks, mistake-check modes (*Off / Conflicts Only / Check Against Solution*), and victory summary.
- **Technical Notes**:
  - Persist in-progress puzzle state (entries, pencil marks, elapsed time) in `localStorage` keyed by puzzle slug so accidental refreshes never lose progress.
  - Auto-prune peer candidates (row/col/box/cage) when a digit is entered if the user enables "Auto-clean pencil marks".
  - Trigger a celebratory (reduced-motion respectful) completion modal via Template Partial showing solve time, hints used, and difficulty tier.
- **Acceptance Criteria**:
  - [ ] Users can start an instant Classic or Killer game at Easy/Medium/Hard/Expert pulled from the pre-warmed puzzle pool (`E3-T3`).
  - [ ] Timer pauses automatically on tab hide / pause button and restores cleanly on page reload.
  - [ ] Vitest unit tests verify auto-candidate pruning, victory detection, and state serialization.

---

#### `E5-T2`: Implement Puzzle Import / Export Hub (81-Char, Killer JSON & Community Schemas)
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p1`, `size:m`
- **Depends on**: `E2-T1`, `E4-T3`
- **Description**:
  Build an Import/Export modal and backend parser/serializer supporting Classic 81-character strings (`.`, `0`, or whitespace-formatted 9×9 text grids) and Killer Sudoku JSON formats (canonical project schema + adapter for common F-Puzzles / SudokuPad-style cage definitions).
- **Technical Notes**:
  - Implement pure-Python parsers/serializers in `sudoku_engine/io.py` with strict validation and detailed line/field error messages.
  - Export options: copy 81-char string, download Killer `.json`, copy shareable URL.
  - Sanitize all imported text rigorously (length caps, character allowlists).
- **Acceptance Criteria**:
  - [ ] Round-trip export → import preserves 100% of givens and Killer cages for both Classic and Killer puzzles.
  - [ ] Friendly validation errors pinpoint invalid cage coordinates, bad sums, or wrong grid length via Template Partial.
  - [ ] Unit tests cover malformed inputs, whitespace variants, community JSON adapters, and round-trip fidelity.

---

#### `E5-T3`: Implement Shareable Permalinks (`secrets` Slugs) & Print-Friendly Stylesheet
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p1`, `size:s`
- **Depends on**: `E3-T1`, `E4-T3`
- **Description**:
  Allow any entered or generated puzzle to be saved and shared via a short, unguessable permalink (`/p/<slug>/`) generated with Python's `secrets` module, plus a clean printable view (`/p/<slug>/print/` and `@media print` CSS).
- **Technical Notes**:
  - Deduplicate shared puzzles by `canonical_hash` so identical puzzles reuse an existing canonical slug (or create a fresh `secrets.token_urlsafe(8)` slug on first save).
  - Add OpenGraph / meta description tags summarizing variant, difficulty tier, and clue/cage count.
  - `@media print` CSS hides toolbars/nav, forces crisp monochrome gridlines, dashed Killer cage borders, high-legibility sum badges, and an optional toggle to print puzzle-only vs. puzzle + solution page.
- **Acceptance Criteria**:
  - [ ] Clicking "Share Puzzle" returns a permanent `/p/<slug>/` URL using a `secrets`-generated slug and copies it to clipboard.
  - [ ] Visiting `/p/<slug>/` loads the exact Classic or Killer puzzle into the workspace (defaulting to Play Mode or Solver Mode via query param).
  - [ ] Print preview renders cleanly on a single Letter/A4 page with legible Killer cage borders and sums.
  - [ ] Unit tests verify slug generation via `secrets`, canonical deduplication, 404 handling for unknown slugs, and print view rendering.

---

#### `E5-T4`: Build Daily Challenge Engine & Puzzle Archive
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p1`, `size:m`
- **Depends on**: `E3-T3`, `E5-T1`
- **Description**:
  Launch a **Daily Challenge** hub (`/daily/`) featuring one Classic Sudoku and one Killer Sudoku every day (UTC), pre-generated by a scheduled Django 6.0 background task, with a browsable archive and completion tracking.
- **Technical Notes**:
  - `DailyChallenge` model: `challenge_date` (unique with `variant`), `puzzle` FK, `published_at`.
  - Management command (`generate_daily_challenges --days-ahead 7`) invoking `@task(queue_name="generator")` so a 7-day buffer is always pre-generated and verified unique ahead of time.
  - Track anonymous session completion (cookie/localStorage) and authenticated user completions + streaks in PostgreSQL (`SolveAttempt` model).
  - Render archive calendar and daily stats using Django 6.0 Template Partials.
- **Acceptance Criteria**:
  - [ ] `/daily/` serves today's Classic and Killer puzzles cleanly and never exposes future scheduled dates (`challenge_date > today`).
  - [ ] Submitting a completed Daily puzzle verifies the solution server-side and records solve time & hint count.
  - [ ] Management command + background task safely idempotently pre-generates upcoming challenges without overwriting existing ones.
  - [ ] Unit tests verify date gating (no future leaks), server-side solution verification, streak calculation, and idempotent generation.

---

#### `E5-T5`: Add Optional User Accounts, Saved Puzzle Library & Personal Statistics
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p2`, `size:m`
- **Depends on**: `E5-T3`, `E5-T4`
- **Description**:
  Add optional user registration/authentication (keeping anonymous solving & playing 100% frictionless) so returning players can bookmark puzzles, manage custom Killer creations, sync daily streaks across devices, and review solve statistics.
- **Technical Notes**:
  - Use Django 6.0's built-in authentication (`AbstractUser` custom user model configured early in `E1-T2` or cleanly isolated `accounts` app—**recommended: define custom `User` in `E1-T2` before first migration!**).
  - Use `secrets` for any custom verification/API tokens and Django 6.0's modernized email API (`django.core.mail`) dispatched via `@task` background tasks for password resets / email verification.
  - Dashboard (`/account/`) shows saved puzzles, created puzzles, average solve time by variant/difficulty, and current/longest daily streak rendered via Template Partials.
- **Acceptance Criteria**:
  - [ ] Anonymous users retain full access to solver, play mode, hints, sharing, and daily challenges without logging in.
  - [ ] Authenticated users can register, log in, log out, reset passwords (email sent via background task), save/unsave puzzles, and view personal stats.
  - [ ] Authorization tests verify users cannot modify or delete another user's saved collections or private drafts.

---

### Epic 6 (`E6`): Public API, Extensible Variants & Optional OCR Import

- **Labels**: `type:epic`, `area:api`, `area:solver`, `priority:p2`
- **Goal**: Expand the platform's reach by offering a documented JSON API for developers/scripts, leveraging the solver architecture for additional popular Sudoku variants, and enabling async photo/screenshot puzzle imports.
- **Exit Criteria**: Versioned `/api/v1/` endpoints are live with OpenAPI docs and rate limiting; Diagonal (X-Sudoku) and Anti-Knight/Anti-King variants work end-to-end; optional OCR photo import parses grids asynchronously into an editable confirmation UI.

---

#### `E6-T1`: Build Versioned Public JSON REST API (`/api/v1/`) with OpenAPI Docs & API Keys
- **Labels**: `type:feature`, `area:api`, `priority:p2`, `size:m`
- **Depends on**: `E3-T3`, `E3-T4`, `E5-T5`
- **Description**:
  Expose a clean, versioned JSON API (`/api/v1/`) for programmatic solving, validation, step hints, cage combinations, and puzzle generation, secured by Redis rate limiting and optional `secrets`-generated API tokens.
- **Technical Notes**:
  - Endpoints:
    - `POST /api/v1/solve/` (returns `200` on fast sync solve or `202 Accepted` with `job_token` + `status_url` for async worker execution)
    - `GET /api/v1/jobs/<job_token>/`
    - `POST /api/v1/validate/`
    - `POST /api/v1/hints/`
    - `GET /api/v1/killer/combinations/`
    - `POST /api/v1/generate/`
  - Generate API keys via `secrets.token_urlsafe(32)`, storing only a salted/SHA-256 hash + short non-secret prefix in PostgreSQL (never plaintext).
  - Serve an OpenAPI 3.1 JSON schema (`/api/v1/openapi.json`) and CSP-compliant API documentation page.
- **Acceptance Criteria**:
  - [ ] All endpoints validate input schemas strictly and return consistent RFC 9457 (`application/problem+json`) error payloads.
  - [ ] API keys are generated via `secrets`, stored hashed, revocable, and grant higher Redis rate-limit tiers.
  - [ ] `pytest-django` tests cover every endpoint, 200 vs. 202 async flow, problem+json errors, auth, and rate limiting.

---

#### `E6-T2`: Extend Constraint Engine & UI with Composable Sudoku Variants (Diagonal, Anti-Knight, Anti-King)
- **Labels**: `type:feature`, `area:solver`, `area:frontend`, `priority:p2`, `size:l`
- **Depends on**: `E2-T4`, `E4-T3`
- **Description**:
  Refactor/extend the solver constraint layer into a composable `Constraint` protocol so Classic and Killer puzzles can optionally combine **Diagonal (X-Sudoku)**, **Anti-Knight**, and **Anti-King** rules seamlessly in both the solver and UI.
- **Technical Notes**:
  - Engine: `Constraint` protocol contributing peer masks (Anti-Knight offsets `(±1, ±2)`, Anti-King adjacent 8 neighbors, Main/Anti diagonals) cleanly into bitmask propagation, uniqueness checking, human-logic explanation steps, and difficulty grading.
  - UI: Variant modifier checkboxes in workspace (`X-Diagonals`, `Anti-Knight`, `Anti-King`), subtle diagonal shading on the 9×9 grid, and conflict highlighting reflecting active variant constraints.
  - Persistence: Store active modifier flags in `Puzzle` and include them in `canonical_hash` calculation.
- **Acceptance Criteria**:
  - [ ] Solver accurately solves and checks uniqueness for Killer + Diagonal, Classic + Anti-Knight, and combined variants.
  - [ ] Client-side conflict detection highlights diagonal, knight-move, and king-move violations when enabled.
  - [ ] Canonical hashes distinguish identical givens with different active variant modifiers.
  - [ ] Unit tests cover every new constraint individually and combined with Killer cages.

---

#### `E6-T3`: Add Async Photo / Screenshot Puzzle Importer (Background Task OCR Pipeline)
- **Labels**: `type:feature`, `area:backend`, `area:frontend`, `priority:p2`, `size:l`
- **Depends on**: `E3-T3`, `E4-T4`
- **Description**:
  Allow users to upload a clean photo or screenshot of a Classic Sudoku grid, process it asynchronously in an external background worker task, and load the extracted digits into the interactive board with confidence highlights for mandatory user verification before solving.
- **Technical Notes**:
  - Validate uploaded image type (PNG/JPEG/WebP via magic bytes, not just file extension), max size (e.g., 5 MB), and strip EXIF metadata immediately; delete temporary files immediately after task completion (privacy-by-design).
  - Run grid detection & digit recognition strictly in a dedicated `ocr` queue via Django 6.0 `@task` so web workers are never blocked.
  - Highlight low-confidence recognized cells in amber inside the editor so the user can fix any misread digit in seconds before clicking Solve.
- **Acceptance Criteria**:
  - [ ] Uploaded images are strictly validated by magic bytes/size, processed off-request in the worker, and purged from disk after extraction.
  - [ ] Low-confidence digits are visually flagged for review in the interactive grid.
  - [ ] Unit tests cover file-type spoofing rejection, size limits, async task cleanup (even on failure), and UI confidence rendering.

---

### Epic 7 (`E7`): Accessibility, Security Hardening, Observability & Production Readiness

- **Labels**: `type:epic`, `area:infra`, `priority:p1`
- **Goal**: Ensure the application is inclusive (WCAG 2.2 AA), hardened against web and compute abuse, observable in production, and well-documented for contributors and operators.
- **Exit Criteria**: Keyboard and screen-reader users can operate both Classic and Killer workflows; strict CSP passes with zero violations; structured logs and worker alerts are verified under load; full operator and contributor docs exist.

---

#### `E7-T1`: WCAG 2.2 AA Accessibility Audit & Keyboard/Screen-Reader Support for Killer Grids
- **Labels**: `accessibility`, `area:frontend`, `priority:p1`, `size:m`
- **Depends on**: `E4-T5`, `E5-T1`
- **Description**:
  Make the 9×9 Sudoku board, Killer cage editor, combination calculator, and hint walkthrough fully operable via keyboard and assistive technologies conforming to WCAG 2.2 AA.
- **Technical Notes**:
  - Implement ARIA `role="grid"` / `role="gridcell"` with descriptive `aria-label` announcing coordinates, value/pencil marks, given/conflict status, and Killer cage membership & sum (e.g., *"Row 1 Column 2, empty, Cage sum 15 with 3 cells"*).
  - Use `aria-live="polite"` regions for hint text, async job completion, and validation feedback.
  - Support keyboard-only Killer cage creation (anchor cell + arrow keys + shortcut to group into cage + sum input modal).
  - Audit color contrast (≥4.5:1 text, ≥3:1 non-text UI components) in both light and dark modes, plus `prefers-reduced-motion` compliance.
- **Acceptance Criteria**:
  - [ ] Full Classic and Killer workflows (create cage, enter sum, solve, step through hints) are completable without a mouse.
  - [ ] Automated accessibility checks (axe-core / Playwright a11y audit) report zero critical or serious violations across primary pages.
  - [ ] Contrast and reduced-motion requirements verified in both light and dark themes.

---

#### `E7-T2`: Security Hardening, Strict CSP Enforcement Audit & Container Verification
- **Labels**: `type:security`, `area:backend`, `area:infra`, `priority:p1`, `size:m`
- **Depends on**: `E1-T3`, `E5-T5`, `E6-T1`
- **Description**:
  Perform an end-to-end security review of Django 6.0 production settings, strict `SECURE_CSP` enforcement, CSRF/session/cookie flags, dependency vulnerability scanning, and non-root Docker runtime hardening.
- **Technical Notes**:
  - Verify `python manage.py check --deploy` passes with zero warnings in production config (`SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS`, `SECURE_CONTENT_TYPE_NOSNIFF`).
  - Crawl all pages and partials in an automated browser test asserting zero `Content-Security-Policy` console violations.
  - Add automated dependency auditing (`pip-audit` / `npm audit`) and Ruff security checks (`S`) to CI.
  - Audit codebase confirming zero uses of `random` for tokens/slugs and zero secrets committed or leaked in logs.
- **Acceptance Criteria**:
  - [ ] `python manage.py check --deploy` passes cleanly under `config.settings.prod`.
  - [ ] Automated browser smoke tests verify zero CSP violations across Workspace, Killer Calculator, Daily Challenge, Share, and Account pages.
  - [ ] CI runs dependency vulnerability checks and fails on high/critical unpatched vulnerabilities.
  - [ ] Security regression unit tests cover CSRF protection, secure cookie flags, and header presence.

---

#### `E7-T3`: Observability, Worker Resilience & Worst-Case Solver Stress Benchmarking
- **Labels**: `type:perf`, `area:infra`, `area:backend`, `priority:p1`, `size:m`
- **Depends on**: `E3-T3`, `E3-T4`, `E6-T1`
- **Description**:
  Instrument structured request/task correlation logging, operational metrics, worker failure recovery/pruning, and stress tests against adversarial Classic and Killer puzzles.
- **Technical Notes**:
  - Middleware attaching a `secrets.token_hex(8)` request correlation ID to `logging` context and propagating it into enqueued Django 6.0 background tasks.
  - Expose internal metrics / operational health view (queue depth, failed RQ jobs, cache hit ratio, p50/p95 solve latency, pool stock levels) gated by staff auth or internal network.
  - Add scheduled/CLI cleanup for stale `SolveJob` rows and expired failed RQ jobs.
  - Build a stress test suite with adversarial near-empty Killer grids and unsolvable deep-backtrack traps confirming timeout guards prevent worker OOM or starvation.
- **Acceptance Criteria**:
  - [ ] Every web request and corresponding async worker execution shares a structured correlation ID in logs.
  - [ ] Adversarial worst-case puzzles terminate cleanly within configured timeout budgets without crashing or stalling the RQ worker pool.
  - [ ] Stale job cleanup command is tested and documented.

---

#### `E7-T4`: Documentation, Architecture Decision Records (ADRs) & Deployment Runbook
- **Labels**: `documentation`, `area:infra`, `priority:p1`, `size:s`
- **Depends on**: `E1-T6`, `E5-T2`, `E7-T3`
- **Description**:
  Write thorough developer, user, and operations documentation covering local setup, architecture decisions, Killer JSON specification, CLI usage, and production Docker deployment.
- **Technical Notes**:
  - Update [README.md](../README.md) with feature overview, 3-command local quickstart (`docker compose up` & `uv`), CLI examples, and testing/linting commands.
  - Add `docs/adr/` documenting key technical choices:
    - `ADR-001`: Pure-Python `sudoku_engine` decoupled from Django.
    - `ADR-002`: Django 6.0 `django.tasks` with `django-tasks-rq` (Redis) vs. `django-tasks-db`.
    - `ADR-003`: Vite vs. esbuild with Django staticfiles & strict native CSP.
    - `ADR-004`: Custom `User` model & anonymous-first persistence strategy.
  - Add `docs/killer-format.md` specifying the canonical Killer JSON schema and community format adapters.
  - Add `docs/runbook.md` covering migrations, scaling RQ workers, rotating secrets, monitoring queues, and PostgreSQL/Redis backups.
- **Acceptance Criteria**:
  - [ ] A fresh developer can follow [README.md](../README.md) from clone to running tests and local Docker stack without external help.
  - [ ] All 4 ADRs, Killer JSON spec, and deployment runbook are complete and linked from [README.md](../README.md).
