# Production Deployment & Operations Runbook

This runbook covers deploying, securing, scaling, monitoring, maintaining, and backing up the Sudoku & Killer Sudoku Solver platform in production.

## 1. Production Docker Compose Deployment (`compose.prod.yaml`)

The production stack layers `compose.prod.yaml` on top of `compose.yaml`. The multi-stage `Dockerfile` builds Vite 8 + Tailwind CSS v4 assets, installs Python 3.14 dependencies via `uv`, runs `collectstatic --noinput` as non-root `appuser` (UID/GID `10001`), and runs both `web` (Gunicorn + WhiteNoise) and `worker` (RQ) with:

- `read_only: true` root filesystem + `/tmp` tmpfs
- `security_opt: ["no-new-privileges:true"]`
- `cap_drop: ["ALL"]`
- `restart: unless-stopped`

### Required Production `.env` Configuration

Copy `.env.example` to `.env` (never commit `.env`) and set strong production values:

```bash
# Generate a high-entropy secret key
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

Key environment variables for `config.settings.prod`:

| Variable | Example / Requirement |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required (`ImproperlyConfigured` if empty); 50+ random characters |
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` |
| `DJANGO_DEBUG` | `false` (forced `False` in `prod.py`) |
| `ALLOWED_HOSTS` | `sudoku.example.com,127.0.0.1` (include `127.0.0.1` for container healthchecks) |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Strong unique credentials |
| `DATABASE_URL` | `postgres://<user>:<password>@postgres:5432/<db>` |
| `REDIS_URL` | `redis://redis:6379/0` |
| `VITE_DEV_MODE` | `false` |
| `CSP_REPORT_ONLY` | `false` (enforces strict `SECURE_CSP`) |
| `SECURE_SSL_REDIRECT` | `true` (default in `prod.py`; `/healthz/` and `/readyz/` are exempt) |
| `SECURE_HSTS_SECONDS` | `31536000` (1 year default) |
| `DJANGO_LOG_LEVEL` | `INFO` |

### Build & Start

```bash
docker compose -f compose.yaml -f compose.prod.yaml up -d --build
```

Verify container health:

```bash
docker compose -f compose.yaml -f compose.prod.yaml ps
```

## 2. Deployment Security Check (`manage.py check --deploy`)

Run Django's deployment check suite before exposing a release to production traffic:

```bash
docker compose -f compose.yaml -f compose.prod.yaml exec web \
  python src/manage.py check --deploy --fail-level WARNING
```

`config.settings.prod` enforces:
- `DEBUG = False`, `VITE_DEV_MODE = False`
- `SECURE_SSL_REDIRECT = True` with `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` and `SECURE_REDIRECT_EXEMPT = [r"^healthz/$", r"^readyz/$"]`
- `SESSION_COOKIE_SECURE = True`, `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE = "Lax"`
- `CSRF_COOKIE_SECURE = True`, `CSRF_COOKIE_SAMESITE = "Lax"`
- `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`, `SECURE_HSTS_PRELOAD = True`
- `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"`, `X_FRAME_OPTIONS = "DENY"`
- Strict native Django 6.0 `ContentSecurityPolicyMiddleware` (`SECURE_CSP` with per-request `csp_nonce`)

Ensure your reverse proxy (Nginx / Caddy / ALB) terminates TLS and forwards `X-Forwarded-Proto: https` and `Host`.

## 3. Applying Database Migrations Safely

Always inspect pending migrations and back up PostgreSQL before running migrations in production:

```bash
# 1. Inspect current migration state
docker compose -f compose.yaml -f compose.prod.yaml exec web \
  python src/manage.py showmigrations

# 2. Preview the exact migration plan
docker compose -f compose.yaml -f compose.prod.yaml exec web \
  python src/manage.py migrate --plan

# 3. Apply migrations non-interactively
docker compose -f compose.yaml -f compose.prod.yaml exec web \
  python src/manage.py migrate --noinput
```

For zero-downtime deployments, follow expand-and-contract migrations: add nullable columns or new tables first, deploy application code that writes both schemas, backfill data, and drop legacy columns in a subsequent release.

## 4. Scaling RQ Workers Across Queues

`src/config/settings/base.py` configures four Redis-backed `django.tasks` queues:

- **`default`**: Fast operational tasks (`send_account_email_task`, `ping_worker`).
- **`solver`**: CPU-bound asynchronous Sudoku solves (`solve_puzzle_task`, default timeout `15.0s`).
- **`generator`**: Puzzle pool replenishment and Daily Challenge scheduling (`replenish_puzzle_pool_task`, `generate_daily_challenges_task`, default timeout `20.0s`).
- **`ocr`**: Image/screenshot OCR extraction (`process_ocr_import_task`).

By default, `compose.prod.yaml` runs a single `worker` service listening on `default solver generator`. In production with OCR enabled or high solve volume, isolate and scale worker pools by queue so heavy OCR or generation work never blocks interactive solves:

```bash
# Scale the default/solver/generator worker pool
docker compose -f compose.yaml -f compose.prod.yaml up -d --scale worker=3

# Run a dedicated worker for the OCR queue (separate container or host service)
docker compose -f compose.yaml -f compose.prod.yaml run -d --no-deps --name sudoku-worker-ocr worker \
  python src/manage.py rqworker --job-class django_tasks_rq.Job ocr

# Or run dedicated solver-only workers on CPU-optimized nodes
python src/manage.py rqworker --job-class django_tasks_rq.Job solver
```

> **Note**: Always pass `--job-class django_tasks_rq.Job` to `rqworker` so `django-tasks-rq` task metadata and result serialization work correctly.

## 5. Secret & API Key Rotation

### Rotating `DJANGO_SECRET_KEY`
1. Generate a new 50-character secret via `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`.
2. Update `DJANGO_SECRET_KEY` in `.env` / your secret manager.
3. Restart `web` and `worker` containers:
   ```bash
   docker compose -f compose.yaml -f compose.prod.yaml up -d --force-recreate web worker
   ```
4. **Impact**: Rotating `DJANGO_SECRET_KEY` invalidates active user sessions, CSRF tokens, and signed password-reset links (users will simply sign in again). To perform zero-logout rotation, temporarily add the previous key to `SECRET_KEY_FALLBACKS` in settings before removing it after the session cookie lifetime expires.

### Issuing & Rotating `/api/v1/` `APIKey`s
API keys (`api.models.APIKey`) are stored as salted SHA-256 digests (`sk_...` prefix) and can be rotated with zero downtime for clients:

```bash
# Create a replacement key for a user (prints the one-time plaintext key)
docker compose -f compose.yaml -f compose.prod.yaml exec web \
  python src/manage.py shell -c "
from django.contrib.auth import get_user_model
from api.models import APIKey
user = get_user_model().objects.get(username='api-client')
key_obj, raw_key = APIKey.create_for_user(user=user, name='prod-v2', rate_limit_per_min=120)
print('PREFIX:', key_obj.key_prefix, 'RAW_KEY:', raw_key)
"
```

1. Distribute the new `sk_...` key to the API consumer (`Authorization: Bearer sk_...` or `X-API-Key: sk_...`).
2. Confirm traffic on the new key via `APIKey.last_used_at` in Django Admin (`/admin/api/apikey/`).
3. Permanently revoke the old key in Django Admin or via shell:
   ```bash
   docker compose -f compose.yaml -f compose.prod.yaml exec web \
     python src/manage.py shell -c "
   from api.models import APIKey
   key = APIKey.objects.get(key_prefix='sk_OLD_PREF')
   key.revoke()
   "
   ```

## 6. Monitoring, Probes & Structured Logging

### Health & Readiness Endpoints
- **`GET /healthz/`**: Lightweight liveness probe returning `200 {"status": "ok"}`. Exempt from `SECURE_SSL_REDIRECT`. Use for container/orchestrator liveness checks.
- **`GET /readyz/`**: Deep readiness probe executing PostgreSQL `SELECT 1` and an ephemeral Redis cache write/read/delete round-trip. Returns `200 {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}` or `503 {"status": "unavailable", ...}`. Use for load balancer target health checks.

```bash
curl -fsS http://127.0.0.1:8000/healthz/
curl -fsS http://127.0.0.1:8000/readyz/
```

### Internal Operational Metrics (`GET /ops/metrics/`)
- Requires an authenticated staff session (`request.user.is_staff`); returns `403` JSON for anonymous or non-staff requests.
- Returns structured JSON containing:
  - `solve_jobs`: counts grouped by lifecycle status (`pending`, `running`, `succeeded`, `failed`, `timeout`)
  - `ocr_jobs`: counts grouped by lifecycle status (`pending`, `running`, `succeeded`, `failed`)
  - `pool_stock`: counts grouped by `(variant, difficulty_tier)` for `is_pool_puzzle=True`
  - `solve_latency_ms`: `count`, `p50`, and `p95` computed from recent succeeded `SolveJob.duration_ms`
  - `redis`: connectivity status and RQ queue depths across `default`, `solver`, `generator`, and `ocr`

### Structured Logs, Correlation IDs & CSP Reports
- All logs emit single-line JSON to `stdout`/`stderr` via `config.logging_utils.JsonLogFormatter`.
- `RequestCorrelationMiddleware` reads (or generates) `X-Request-ID`, echoes it on HTTP responses, attaches `correlation_id` to all request logs, and propagates it into enqueued `solve_puzzle_task` and `process_ocr_import_task` worker logs.
- Browser CSP violations posted to `POST /csp-report/` (capped at 16 KiB) are sanitized and logged under the `config.security` logger (`event="csp_violation"`).

## 7. Scheduled Maintenance Jobs

Configure host `cron`, systemd timers, or Kubernetes `CronJob`s for the two built-in operational management commands:

### 1. Prune Stale Background Jobs (`cleanup_stale_jobs`)
Deletes terminal or stuck `SolveJob` and `OCRImportJob` records older than `--older-than-hours` (default: `24`) and purges any lingering temporary OCR image files:

```bash
# Preview deletions without modifying the database
docker compose -f compose.yaml -f compose.prod.yaml exec -T web \
  python src/manage.py cleanup_stale_jobs --older-than-hours 24 --dry-run

# Run hourly or daily via cron (example: daily at 03:15 UTC)
15 3 * * * cd /srv/sudoku-solver && docker compose -f compose.yaml -f compose.prod.yaml exec -T web python src/manage.py cleanup_stale_jobs --older-than-hours 24
```

### 2. Schedule Upcoming Daily Challenges (`generate_daily_challenges`)
Idempotently populates Classic and Killer Daily Challenges for the next 7 UTC days (reusing unused pool puzzles or generating fresh unique puzzles):

```bash
# Enqueue onto the generator RQ queue (recommended in production)
docker compose -f compose.yaml -f compose.prod.yaml exec -T web \
  python src/manage.py generate_daily_challenges --days-ahead 7

# Example cron entry: daily at 00:05 UTC
5 0 * * * cd /srv/sudoku-solver && docker compose -f compose.yaml -f compose.prod.yaml exec -T web python src/manage.py generate_daily_challenges --days-ahead 7
```

## 8. PostgreSQL & Redis Backup and Restore

### PostgreSQL 17 Backup & Restore

```bash
# Create a compressed custom-format dump (safe while running)
mkdir -p backups
docker compose -f compose.yaml -f compose.prod.yaml exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-sudoku}" -d "${POSTGRES_DB:-sudoku}" -Fc \
  > "backups/sudoku-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Verify backup archive integrity
pg_restore --list backups/sudoku-<timestamp>.dump | head -n 20
```

To restore into a fresh or maintenance-stopped stack:

```bash
# Stop web and worker to prevent concurrent writes during restore
docker compose -f compose.yaml -f compose.prod.yaml stop web worker

# Restore the dump (recreating objects cleanly)
docker compose -f compose.yaml -f compose.prod.yaml exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-sudoku}" -d "${POSTGRES_DB:-sudoku}" \
  --clean --if-exists --no-owner \
  < backups/sudoku-<timestamp>.dump

# Bring application services back online and verify readiness
docker compose -f compose.yaml -f compose.prod.yaml start web worker
curl -fsS http://127.0.0.1:8000/readyz/
```

### Redis 7 Backup & Restore

Redis holds ephemeral solution cache entries, rate-limit counters, and in-flight RQ queues. PostgreSQL remains the source of truth for all puzzles, solutions, users, and job records, so a Redis cold start is non-destructive; however, you can snapshot `dump.rdb` before maintenance:

```bash
# Trigger an asynchronous RDB snapshot and copy it out of the container
docker compose -f compose.yaml -f compose.prod.yaml exec -T redis redis-cli BGSAVE
docker compose -f compose.yaml -f compose.prod.yaml exec -T redis redis-cli LASTSAVE
docker compose -f compose.yaml -f compose.prod.yaml cp redis:/data/dump.rdb \
  "backups/redis-$(date -u +%Y%m%dT%H%M%SZ).rdb"
```

To restore a Redis RDB snapshot:

```bash
docker compose -f compose.yaml -f compose.prod.yaml stop worker web redis
docker compose -f compose.yaml -f compose.prod.yaml cp \
  backups/redis-<timestamp>.rdb redis:/data/dump.rdb
docker compose -f compose.yaml -f compose.prod.yaml start redis web worker
curl -fsS http://127.0.0.1:8000/readyz/
```
