# Sudoku & Killer Sudoku Solver

A modern Classic 9×9 and Killer Sudoku solver and interactive web platform combining a decoupled pure-Python solver engine (`sudoku_engine`) with a Django 6.0 web application, strict native Content Security Policy, external Redis-backed background workers, and a TypeScript 7.0 + Tailwind CSS v4 frontend.

See the full architecture blueprint, epic roadmap, and Definition of Done in [docs/project-plan.md](docs/project-plan.md).

## Tech Stack

| Layer | Technology |
| --- | --- |
| **Language & Runtime** | Python 3.14 managed with `uv` |
| **Web Framework** | Django 6.0 (native Template Partials, native CSP Middleware, `django.tasks`) |
| **Background Worker** | `django-tasks-rq` (Redis-backed RQ external worker on `default`, `solver`, `generator` queues) |
| **Database & Cache** | PostgreSQL 17 (`psycopg` v3) + Redis 7 |
| **Frontend** | TypeScript 7.0, Tailwind CSS v4, Vite, Vitest |
| **Static Assets & WSGI** | WhiteNoise (`CompressedManifestStaticFilesStorage`) + Gunicorn |
| **Quality Tooling** | `ruff` (lint + format + Google docstrings + security), `ty`, `pytest-django`, `pytest-cov` |
| **Containers & CI** | Multi-stage Docker (`node:22-slim` → `python:3.14-slim`), Docker Compose, GitHub Actions |

## Quickstart

### Option 1: Docker Compose (Recommended)

`docker compose up --build` loads `compose.yaml` + `compose.override.yaml` automatically, starting PostgreSQL 17, Redis 7, Django (`runserver` with live reload), the external RQ background worker, and the Vite dev server (`http://localhost:5173`).

```bash
cp .env.example .env
docker compose up --build
```

Verify the stack is healthy:

```bash
# Check container health status
docker compose ps

# Liveness & readiness probes
curl -fsS http://localhost:8000/healthz/
curl -fsS http://localhost:8000/readyz/

# Enqueue a diagnostic background task on the external RQ worker
docker compose exec web python src/manage.py shell -c \
  "from puzzles.tasks import ping_worker; result = ping_worker.enqueue('smoke-test'); print(result.id)"
docker compose logs --tail=20 worker
```

#### Production-Parity Stack

Run the hardened Gunicorn + WhiteNoise + RQ worker stack (non-root UID `10001`, read-only root filesystem, prebuilt static assets, no Vite dev server):

```bash
# Ensure .env contains a strong DJANGO_SECRET_KEY and POSTGRES_PASSWORD
docker compose -f compose.yaml -f compose.prod.yaml up -d --build
docker compose -f compose.yaml -f compose.prod.yaml exec web python src/manage.py migrate --noinput
```

### Option 2: Local Host Development (`uv` + Node 22)

Requires Python 3.14, `uv`, Node.js 22, and running PostgreSQL 17 & Redis 7 instances (or start just the data services via `docker compose up -d postgres redis`).

```bash
cp .env.example .env
# Start Postgres & Redis containers if not running locally
docker compose up -d postgres redis

# Point local host commands at the exposed loopback ports
export DATABASE_URL=postgres://sudoku:sudoku@localhost:5432/sudoku
export REDIS_URL=redis://localhost:6379/0

uv sync --dev
uv run python src/manage.py migrate
uv run python src/manage.py runserver 0.0.0.0:8000
```

In separate terminals, start the external background worker and frontend Vite dev server:

```bash
# External Django 6.0 Background Tasks RQ worker
uv run python src/manage.py rqworker --job-class django_tasks_rq.Job default solver generator

# Frontend dev server (Tailwind CSS v4 + TypeScript 7.0)
cd frontend
npm install
npm run dev
```

## Quality Checks

Run the same checks enforced by `.github/workflows/ci.yml` locally before opening a pull request:

```bash
# Python lint, formatting, docstring & security rules
uv run ruff check .
uv run ruff format --check .

# Python strict static type checking
uv run ty check

# Python unit & integration tests with coverage
uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=85

# Frontend TypeScript 7.0 typecheck, Vitest unit tests & production build
cd frontend
npm run typecheck
npm run test
npm run build
```

## Project Layout

```text
.
├── Dockerfile                  # Multi-stage build (frontend-builder -> python-builder -> runtime)
├── compose.yaml                # Base stack (postgres, redis, web, worker)
├── compose.override.yaml       # Local dev overrides (runserver, source mounts, Vite dev server)
├── compose.prod.yaml           # Production-parity overrides (Gunicorn, read-only rootfs, restart policy)
├── .env.example                # Documented environment variable defaults
├── .github/workflows/ci.yml    # GitHub Actions CI pipeline
├── docs/project-plan.md        # Architecture blueprint, roadmap & Definition of Done
├── frontend/                   # TypeScript 7.0, Tailwind CSS v4, Vite & Vitest workspace
├── src/                        # Django 6.0 project (`config`, `accounts`, `puzzles`) & `sudoku_engine`
└── tests/                      # `pytest-django` and pure-Python test suite
```