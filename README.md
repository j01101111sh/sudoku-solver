# Sudoku & Killer Sudoku Solver

A modern Classic 9×9 and Killer Sudoku solver, generator, and interactive web platform combining a decoupled pure-Python solver engine (`sudoku_engine`) with a Django 6.0 web application, strict native Content Security Policy, external Redis-backed background workers, and a TypeScript 7.0 + Tailwind CSS v4 + Vite 8 frontend.

## Features

- **Classic & Killer Sudoku Solver**: Exact bitmask constraint propagation + MRV backtracking solver with uniqueness verification (`max_solutions=2`) and deterministic wall-clock timeout budgets.
- **17-Technique Logical Walkthrough & 5-Tier Grader**: Step-by-step human-style logical solver covering Classic and Killer techniques (`single_cell_cage`, `naked_single`, `cage_last_cell`, `hidden_single`, `unique_cage_combination`, `rule_of_45`, `cage_combination_pruning`, `pointing_pair`, `box_line_reduction`, `naked_pair`, `naked_triple`, `hidden_pair`, `hidden_triple`, `cage_splitting`, `naked_cage_subset`, `x_wing`, plus `fallback_search`) and deterministic 5-tier difficulty grading (`easy`, `medium`, `hard`, `expert`, `diabolical`).
- **Composable Variant Modifiers**: Mix-and-match `diagonal` (X-Sudoku), `anti_knight`, and `anti_king` constraints on top of Classic or Killer puzzles via the `Constraint` protocol in `sudoku_engine.constraints`.
- **Interactive Play Mode & Daily Challenges**: Full keyboard-navigable 9×9 board with pencil marks, undo/redo, conflict highlighting, printable boards (`/p/<slug>/print/`), Killer cage combination helper (`/tools/killer-combinations/`), and scheduled Classic & Killer Daily Challenges (`/daily/`).
- **Optional Accounts & Saved Puzzles**: Anonymous-first experience with zero login wall for solving, playing, sharing (`/p/<slug>/`), or daily play; optional registration (`/account/register/`) unlocks saved puzzle bookmarks (`SavedPuzzle`), solve history, and personal statistics.
- **Versioned Public REST API & OpenAPI 3.1**: JSON API under `/api/v1/` (`/solve/`, `/jobs/<job_token>/`, `/validate/`, `/hints/`, `/killer/combinations/`, `/generate/`, `/openapi.json`, `/docs/`) with RFC 9457 `application/problem+json` errors, per-IP and salted-SHA-256 `APIKey` rate-limiting tiers (`Authorization: Bearer sk_...` or `X-API-Key: sk_...`).
- **Async OCR Photo Importer**: Upload puzzle screenshots or photos at `/import/ocr/`, processed asynchronously on the dedicated `ocr` RQ queue with EXIF stripping, per-cell confidence scores, and unconditional temporary file cleanup.
- **WCAG 2.2 AA Accessibility & Strict CSP**: Roving-tabindex keyboard grid navigation, ARIA live announcements, high-contrast color tokens, zero inline scripts/styles, and native Django 6.0 `ContentSecurityPolicyMiddleware` with per-request `csp_nonce`.

## Tech Stack

| Layer | Technology |
| --- | --- |
| **Language & Runtime** | Python 3.15 managed with `uv` |
| **Web Framework** | Django 6.0 (native Template Partials, native CSP Middleware, `django.tasks`) |
| **Background Worker** | `django-tasks-rq` (Redis-backed RQ external worker on `default`, `solver`, `generator`, `ocr` queues) |
| **Database & Cache** | PostgreSQL 17 (`psycopg` v3) + Redis 7 |
| **Frontend** | TypeScript 7.0, Tailwind CSS v4, Vite 8, Vitest 5 |
| **Static Assets & WSGI** | WhiteNoise (`CompressedManifestStaticFilesStorage`) + Gunicorn |
| **Quality Tooling** | `ruff` (lint + format + Google docstrings + security), `ty`, `pytest-django`, `pytest-cov` |
| **Containers & CI** | Multi-stage Docker (`node:22-slim` → `python:3.15-slim`), Docker Compose, GitHub Actions |

## Quickstart

### Option 1: Docker Compose (Recommended)

`docker compose up --build` loads `compose.yaml` + `compose.override.yaml` automatically, starting PostgreSQL 17, Redis 7, Django (`runserver` with live reload at `http://localhost:8000`), the external RQ background worker, and the Vite 8 dev server (`http://localhost:5173`).

```bash
cp .env.example .env
docker compose up --build
```

Verify the stack is healthy:

```bash
curl -fsS http://localhost:8000/healthz/
curl -fsS http://localhost:8000/readyz/
```

For step-by-step local self-hosting (including home LAN access, port overrides, superuser/daily seeding, and troubleshooting), see [docs/local-hosting.md](docs/local-hosting.md). For internet-facing production deployment with Gunicorn, WhiteNoise, read-only root filesystem, and non-root UID `10001`, see [docs/runbook.md](docs/runbook.md).

### Option 2: Local Host Development (`uv` + Vite)

Requires Python 3.15, `uv`, Node.js `>=22.12.0`, and running PostgreSQL 17 & Redis 7 instances (or start just the data services via `docker compose up -d postgres redis`).

```bash
cp .env.example .env
docker compose up -d postgres redis
export DATABASE_URL=postgres://sudoku:sudoku@localhost:5432/sudoku
export REDIS_URL=redis://localhost:6379/0
uv sync --dev
uv run python src/manage.py migrate
uv run python src/manage.py runserver 0.0.0.0:8000
```

In separate terminals, start the external RQ background worker and the Vite 8 frontend dev server:

```bash
# External Django 6.0 Background Tasks RQ worker
uv run python src/manage.py rqworker --job-class django_tasks_rq.Job default solver generator ocr

# Frontend dev server (TypeScript 7.0 + Tailwind CSS v4 + Vite 8)
cd frontend && npm install && npm run dev
```

## `sudoku-solve` CLI Usage

The pure-Python `sudoku_engine` package exposes the standalone `sudoku-solve` CLI (defined in `pyproject.toml` → `sudoku_engine.cli:main`) with zero Django dependency.

```bash
# Solve a Classic 9x9 Sudoku from an 81-character string (0 or . for empties)
uv run sudoku-solve solve \
  "530070000600195000098000060800060003400803001700020006060000280000419005000080079"

# Solve with step-by-step logical walkthrough (--steps), difficulty grading (--grade), and JSON output
uv run sudoku-solve solve \
  "530070000600195000098000060800060003400803001700020006060000280000419005000080079" \
  --steps --grade --format json

# Solve a Killer Sudoku from a canonical or F-Puzzles/SudokuPad JSON file
uv run sudoku-solve solve --killer path/to/killer_puzzle.json --steps --grade

# Request the next single human-style logical hint
uv run sudoku-solve hint --file path/to/puzzle.json --format text

# Validate a Classic or Killer puzzle and print its canonical SHA-256 hash
uv run sudoku-solve validate --killer path/to/killer_puzzle.json --format json

# Query valid Killer Sudoku cage digit combinations
uv run sudoku-solve combinations --sum 15 --size 2 --exclude 9

# Generate a uniquely solvable Classic or Killer Sudoku puzzle
uv run sudoku-solve generate --variant classic --difficulty hard --seed 42 --include-solution
uv run sudoku-solve generate --variant killer --difficulty medium --format json --include-solution
```

Exit codes: `0` on success, `1` on invalid/unsolvable/non-unique puzzle or file error, `2` on timeout or CLI usage error. Run `uv run sudoku-solve --help` or `uv run sudoku-solve <subcommand> --help` for all options.

## Quality Checks

Run the same checks enforced by `.github/workflows/ci.yml` locally before opening a pull request:

```bash
# Python lint, formatting, Google docstrings & security rules
uv run ruff check .
uv run ruff format --check .

# Python strict static type checking
uv run ty check

# Python unit, integration & benchmark test suite (parallel via pytest-xdist; add `-n 0` to run serially)
uv run pytest

# Frontend TypeScript 7.0 typecheck, Vitest unit tests & production build
cd frontend
npm run typecheck
npm run test
npm run build
```

## Documentation & Architecture Decision Records

- **User & Contributor Guides**:
  - [End-User & Accessibility Guide](docs/user-guide.md) — Interactive Solver & Play Mode walkthrough, Killer Cage Editor & Combination Calculator, OCR photo import review workflow, Daily Challenges, optional accounts, and WCAG 2.2 AA keyboard/screen-reader reference.
  - [Contributing Guide](CONTRIBUTING.md) — Local development workflow, coding standards, testing, and pull request guidelines.
  - [Security Policy](SECURITY.md) — Vulnerability reporting process, supported versions, and security architecture highlights.
  - [Changelog](CHANGELOG.md) — Release history and notable changes.
- **Architecture, Solver & API Reference**:
  - [System Architecture Overview](docs/architecture.md) — Component boundaries, request/worker data flows, persistence, caching, and security controls.
  - [Solver Techniques & Difficulty Grading](docs/solver-techniques.md) — Complete reference for the 17-technique logical solver, bitmask/MRV backtracking, composable modifiers, and 5-tier grading model.
  - [REST API Guide](docs/api-guide.md) — Authentication (`APIKey`), rate limiting, RFC 9457 error handling, async job polling, and `/api/v1/` endpoint examples.
  - [Killer Sudoku JSON Schema & Interop Formats](docs/killer-format.md) — Canonical v1 JSON schema, variant modifiers, validation invariants, SHA-256 fingerprinting, and community format support.
  - [OpenAPI 3.1 Specification](/api/v1/openapi.json) & Interactive API Docs (`/api/v1/docs/`) — Public `/api/v1/` REST endpoints and RFC 9457 error responses.
- **Operations**:
  - [Local Hosting Guide](docs/local-hosting.md) — Local Docker dev stack, production-parity self-hosting (HTTP LAN & HTTPS reverse proxy), native `uv` + Node.js setup, first-run seeding, and troubleshooting.
  - [Production Deployment & Operations Runbook](docs/runbook.md) — `compose.prod.yaml` deployment, `check --deploy`, migrations, RQ worker scaling, secret/API-key rotation, `/healthz/`, `/readyz/`, `/ops/metrics/`, `cleanup_stale_jobs`, and backup/restore.
  - [Architecture Blueprint & Roadmap](docs/project-plan.md) — Full project plan and epic breakdown.
- **Architecture Decision Records (ADRs)**:
  - [ADR-001: Pure-Python Solver Engine Decoupled from Django](docs/adr/ADR-001-pure-python-solver-engine.md)
  - [ADR-002: Django 6.0 `django.tasks` with `django-tasks-rq` (Redis) vs. `django-tasks-db`](docs/adr/ADR-002-django-6-tasks-rq-vs-db.md)
  - [ADR-003: Vite 8 + Tailwind CSS v4 with Django Staticfiles & Strict Native CSP](docs/adr/ADR-003-vite-staticfiles-strict-csp.md)
  - [ADR-004: Custom `User` Model & Anonymous-First Persistence Strategy](docs/adr/ADR-004-custom-user-anonymous-first.md)

## Project Layout

```text
.
├── CHANGELOG.md                # Release history and notable changes
├── CONTRIBUTING.md             # Contributor workflow, standards & PR guidelines
├── SECURITY.md                 # Security policy & vulnerability disclosure process
├── Dockerfile                  # Multi-stage build (frontend-builder -> python-builder -> runtime)
├── compose.yaml                # Base stack (postgres, redis, web, worker)
├── compose.override.yaml       # Local dev overrides (runserver, source mounts, Vite dev server)
├── compose.prod.yaml           # Production-parity overrides (Gunicorn, read-only rootfs, restart policy)
├── .env.example                # Documented environment variable defaults
├── .github/workflows/ci.yml    # GitHub Actions CI pipeline
├── docs/
│   ├── adr/                    # Architecture Decision Records (ADR-001..ADR-004)
│   ├── api-guide.md            # /api/v1/ REST API guide, auth, rate limits & examples
│   ├── architecture.md         # System architecture, data flows & component boundaries
│   ├── killer-format.md        # Canonical Killer JSON schema & import/export formats
│   ├── local-hosting.md        # Local & home-LAN self-hosting guide
│   ├── project-plan.md         # Architecture blueprint & roadmap
│   ├── runbook.md              # Production deployment, monitoring, scaling & backup runbook
│   ├── solver-techniques.md    # 17-technique logical solver & 5-tier grading reference
│   └── user-guide.md           # End-user guide & WCAG 2.2 AA accessibility reference
├── frontend/                   # TypeScript 7.0, Tailwind CSS v4, Vite 8 & Vitest workspace
├── src/
│   ├── accounts/               # Custom User model, optional auth & saved puzzle library
│   ├── api/                    # Versioned /api/v1/ REST API, APIKey auth & OpenAPI 3.1
│   ├── config/                 # Django 6.0 settings, CSP, Vite tags, health & ops endpoints
│   ├── puzzles/                # Web UI views, ORM models, Django 6.0 tasks & OCR service
│   └── sudoku_engine/          # Pure-Python Classic/Killer solver, grader, generator & CLI
└── tests/                      # pytest-django, pure-Python & adversarial stress test suite
```