# Local Hosting Guide

This guide covers everything needed to run and self-host the **Sudoku & Killer Sudoku Solver** on your own machine or home network (LAN), from a 2-command Docker development setup to a production-parity local server and bare-metal `uv` + Node.js hosting.

For internet-facing production deployments, TLS termination, worker scaling, and backup procedures, see [docs/runbook.md](runbook.md).

---

## Prerequisites

Choose the prerequisites for your preferred hosting mode:

| Mode | Required Tools |
| --- | --- |
| **Docker Compose (Recommended)** | Docker Engine 24+ and Docker Compose v2 (`docker compose version`) |
| **Native Host (`uv` + Vite)** | Python 3.14, [`uv`](https://docs.astral.sh/uv/), Node.js `>=22.12.0`, PostgreSQL 17, Redis 7 |

---

## Mode 1: Local Development with Docker Compose (Fastest)

Running `docker compose up --build` automatically loads `compose.yaml` together with `compose.override.yaml`. This starts:

- **`web`** — Django 6.0 development server with auto-reload on `http://localhost:8000`
- **`frontend`** — Vite 8 + Tailwind CSS v4 dev server with HMR on `http://localhost:5173`
- **`worker`** — External `django-tasks-rq` worker connected to Redis
- **`postgres`** — PostgreSQL 17 on `127.0.0.1:5432`
- **`redis`** — Redis 7 on `127.0.0.1:6379`

### Steps

```bash
# 1. Create your local environment file
cp .env.example .env

# 2. Build and start the full stack
docker compose up --build
```

Migrations run automatically on startup in development mode (`compose.override.yaml`). Once all containers are healthy, verify the app:

```bash
curl -fsS http://localhost:8000/healthz/
curl -fsS http://localhost:8000/readyz/
```

Open `http://localhost:8000/` in your browser.

To stop the stack while keeping your PostgreSQL and Redis data:

```bash
docker compose down
```

---

## Mode 2: Local Self-Hosting (Production-Parity Docker)

If you want to host the app continuously on a local workstation, Raspberry Pi / mini-PC, or home LAN without the Vite dev server or Django `DEBUG=True`, use `compose.yaml` + `compose.prod.yaml`. This runs **Gunicorn** with prebuilt **WhiteNoise** compressed static assets, a read-only root filesystem, and non-root UID `10001`.

### 2A. Hosting Over Plain HTTP (`localhost` or Home LAN)

`config.settings.prod` enables HTTPS-only redirects and `Secure` cookies by default. When hosting locally over plain HTTP (no TLS reverse proxy), disable those three flags in `.env` and add your machine's LAN IP or hostname to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`:

```bash
cp .env.example .env
```

Generate a strong secret key:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

Update `.env` for local HTTP hosting (replace `192.168.1.50` with your host's LAN IP if accessing from other devices):

```dotenv
DJANGO_SECRET_KEY=<paste-50+-char-generated-key>
DJANGO_SETTINGS_MODULE=config.settings.prod
DJANGO_DEBUG=false
ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.50
CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://192.168.1.50:8000

# Required for plain HTTP local hosting (keep true behind an HTTPS reverse proxy)
SECURE_SSL_REDIRECT=false
SESSION_COOKIE_SECURE=false
CSRF_COOKIE_SECURE=false

POSTGRES_DB=sudoku
POSTGRES_USER=sudoku
POSTGRES_PASSWORD=<choose-a-local-password>
DATABASE_URL=postgres://sudoku:<choose-a-local-password>@postgres:5432/sudoku
REDIS_URL=redis://redis:6379/0
VITE_DEV_MODE=false
CSP_REPORT_ONLY=false
```

Build, start, and apply database migrations:

```bash
docker compose -f compose.yaml -f compose.prod.yaml up -d --build
docker compose -f compose.yaml -f compose.prod.yaml exec web python src/manage.py migrate --noinput
```

Verify health:

```bash
curl -fsS http://localhost:8000/healthz/
curl -fsS http://localhost:8000/readyz/
```

The site is now reachable at `http://localhost:8000/` (and `http://<LAN-IP>:8000/` from other devices on your network).

### 2B. Hosting Over HTTPS on a Home Server (Caddy Example)

If you terminate TLS locally with Caddy, Nginx, or Tailscale Serve, keep `SECURE_SSL_REDIRECT=true`, `SESSION_COOKIE_SECURE=true`, and `CSRF_COOKIE_SECURE=true` in `.env`, set `ALLOWED_HOSTS=sudoku.local,127.0.0.1` and `CSRF_TRUSTED_ORIGINS=https://sudoku.local`, and proxy to `127.0.0.1:8000`:

```caddyfile
sudoku.local {
    tls internal
    reverse_proxy 127.0.0.1:8000 {
        header_up X-Forwarded-Proto {scheme}
    }
}
```

---

## Mode 3: Native Host Hosting (`uv` + Node.js 22)

To run Python and Vite directly on macOS, Linux, or WSL2 (using either local PostgreSQL/Redis services or Dockerized data containers):

### 1. Start PostgreSQL 17 and Redis 7

Either use your system packages or start only the data containers from `compose.yaml`:

```bash
docker compose up -d postgres redis
```

### 2. Configure Environment and Python Dependencies

```bash
cp .env.example .env
export DJANGO_SETTINGS_MODULE=config.settings.local
export DATABASE_URL=postgres://sudoku:sudoku@localhost:5432/sudoku
export REDIS_URL=redis://localhost:6379/0

uv sync --dev
uv run python src/manage.py migrate
```

### 3. Build or Serve Frontend Assets

For development with live HMR:

```bash
cd frontend
npm install
npm run dev
```

Or to serve prebuilt static assets without running Vite continuously (`VITE_DEV_MODE=false`):

```bash
cd frontend
npm install
npm run build
cd ..
export VITE_DEV_MODE=false
uv run python src/manage.py collectstatic --noinput
```

### 4. Start the Web Server and Background Worker

In one terminal:

```bash
uv run python src/manage.py runserver 0.0.0.0:8000
```

In a second terminal, start the external Django 6.0 Background Tasks RQ worker covering all four queues (`default`, `solver`, `generator`, and `ocr`):

```bash
uv run python src/manage.py rqworker --job-class django_tasks_rq.Job default solver generator ocr
```

---

## First-Run Setup & Optional Services

### Create an Admin / Staff Account

Creating a superuser unlocks Django Admin (`/admin/`) and the staff-only operational metrics endpoint (`/ops/metrics/`):

```bash
# Docker Compose (dev)
docker compose exec web python src/manage.py createsuperuser

# Docker Compose (production-parity)
docker compose -f compose.yaml -f compose.prod.yaml exec web python src/manage.py createsuperuser

# Native host
uv run python src/manage.py createsuperuser
```

### Enable Async OCR Photo Imports (`ocr` Queue)

By default, `compose.yaml` starts `worker` listening on `default`, `solver`, and `generator`. To also process photo/screenshot uploads submitted to `/import/ocr/`, run an OCR worker (either alongside the main stack or in a dedicated terminal):

```bash
# Docker Compose
docker compose exec -d worker python src/manage.py rqworker --job-class django_tasks_rq.Job ocr

# Native host (already included if you passed all four queues above)
uv run python src/manage.py rqworker --job-class django_tasks_rq.Job ocr
```

### Seed Daily Challenges & Puzzle Pool

Daily Challenges (`/daily/`) and the pre-generated puzzle pool are populated by Django 6.0 background tasks. You can trigger them immediately on a fresh local instance:

```bash
docker compose exec web python src/manage.py shell -c "
from puzzles.tasks import generate_daily_challenges_task, replenish_puzzle_pool_task
generate_daily_challenges_task.enqueue()
replenish_puzzle_pool_task.enqueue(variant='classic', difficulty_tier='medium', target_size=5)
"
```

### Create a Local `/api/v1/` API Key

Anonymous callers work out of the box under the anonymous rate limit. To test the higher authenticated API tier, create an `APIKey` in `/admin/api/apikey/` or via the Django shell:

```bash
docker compose exec web python src/manage.py shell -c "
from accounts.models import User
from api.models import APIKey
user = User.objects.filter(is_superuser=True).first()
key, raw_token = APIKey.create_key(name='local-dev', user=user)
print('API Key (shown once):', raw_token)
"
```

Pass the key using `Authorization: Bearer <token>` or `X-API-Key: <token>`.

---

## Local Endpoints Reference

| URL | Description |
| --- | --- |
| `http://localhost:8000/` | Home / landing page |
| `http://localhost:8000/solver/` | Interactive Classic & Killer Sudoku solver workspace |
| `http://localhost:8000/play/` | Play Mode with timer, hints, and mistake checks |
| `http://localhost:8000/tools/killer-combinations/` | Killer Sudoku cage sum combination calculator |
| `http://localhost:8000/daily/` | Daily Classic & Killer Challenges |
| `http://localhost:8000/account/register/` | Optional account registration & saved puzzles |
| `http://localhost:8000/api/v1/docs/` | Interactive OpenAPI 3.1 API documentation |
| `http://localhost:8000/api/v1/openapi.json` | Machine-readable OpenAPI 3.1 schema |
| `http://localhost:8000/admin/` | Django Admin (requires superuser) |
| `http://localhost:8000/healthz/` | Liveness probe |
| `http://localhost:8000/readyz/` | Readiness probe (PostgreSQL + Redis) |
| `http://localhost:8000/ops/metrics/` | Staff-only JSON queue/pool/latency metrics |

---

## Customizing Local Ports

If ports `8000`, `5173`, `5432`, or `6379` are already in use on your machine, override them in `.env` before starting Docker Compose:

```dotenv
WEB_PORT=8080
VITE_PORT=5174
VITE_DEV_SERVER_URL=http://localhost:5174
POSTGRES_PORT=5433
REDIS_PORT=6380
```

---

## Troubleshooting

- **Browser redirects `http://localhost:8000` to `https://localhost:8000` (ERR_SSL_PROTOCOL_ERROR)**:
  You are running `config.settings.prod` without TLS termination. Set `SECURE_SSL_REDIRECT=false`, `SESSION_COOKIE_SECURE=false`, and `CSRF_COOKIE_SECURE=false` in `.env`, then restart `web`.
- **HTTP 400 `DisallowedHost` when accessing from another device on your LAN**:
  Add your machine's LAN IP or hostname to `ALLOWED_HOSTS` in `.env` (for example, `ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.50`).
- **HTTP 403 CSRF verification failed on form submits or login**:
  Include the exact scheme, host, and port in `CSRF_TRUSTED_ORIGINS` (for example, `CSRF_TRUSTED_ORIGINS=http://192.168.1.50:8000`).
- **Unstyled pages or missing JavaScript bundle**:
  In development (`VITE_DEV_MODE=true`), ensure the `frontend` service or `npm run dev` is running on `VITE_DEV_SERVER_URL`. In production-parity mode (`VITE_DEV_MODE=false`), ensure `npm run build` and `python src/manage.py collectstatic --noinput` have been run (done automatically during `docker compose ... --build`).
- **Async solve or OCR jobs stay in `pending` forever**:
  Check that the `worker` container (or `rqworker` process) is running and subscribed to the relevant queue (`solver`, `generator`, `ocr`, `default`). Inspect worker logs with `docker compose logs -f worker`.
- **Reset local database and Redis state completely**:
  ```bash
  docker compose down -v
  docker compose up --build
  ```
