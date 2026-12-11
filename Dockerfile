# syntax=docker/dockerfile:1

# =============================================================================
# Stage 1: Frontend Builder (Node 22 + TypeScript 7.0 + Tailwind CSS v4 + Vite)
# =============================================================================
FROM node:22-slim AS frontend-builder

WORKDIR /app/frontend

# Copy manifest(s) first to maximize Docker layer caching.
# Lockfile glob allows builds to succeed before package-lock.json is committed.
COPY frontend/package.json frontend/package-lock.json* ./
RUN --mount=type=cache,target=/root/.npm \
    if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
    else \
        npm install --no-audit --no-fund; \
    fi

# Copy frontend source and Django templates (required by Tailwind v4 @source scanning).
COPY frontend/ ./
COPY src/templates/ /app/src/templates/

# Build production content-hashed bundles + .vite/manifest.json into /app/src/static_build.
RUN npm run build

# =============================================================================
# Stage 2: Python Dependency Builder (Python 3.14 + uv)
# =============================================================================
FROM python:3.14-slim AS python-builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Install production Python dependencies into /app/.venv.
# Lockfile glob allows builds to succeed before uv.lock is committed.
COPY pyproject.toml uv.lock* ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ -f uv.lock ]; then \
        uv sync --frozen --no-dev --no-install-project; \
    else \
        uv sync --no-dev --no-install-project; \
    fi

# =============================================================================
# Stage 3: Hardened Non-Root Runtime (Python 3.14-slim + Gunicorn + WhiteNoise)
# =============================================================================
FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    DJANGO_SETTINGS_MODULE="config.settings.prod"

WORKDIR /app

# Create a dedicated non-root user and group (UID/GID 10001).
RUN groupadd --gid 10001 --system appuser \
    && useradd --uid 10001 --gid 10001 --system --create-home --home-dir /home/appuser --shell /usr/sbin/nologin appuser \
    && chown appuser:appuser /app

# Copy the pre-built virtual environment, Django source, and built Vite assets.
COPY --from=python-builder --chown=appuser:appuser /app/.venv /app/.venv
COPY --chown=appuser:appuser src/ /app/src/
COPY --from=frontend-builder --chown=appuser:appuser /app/src/static_build /app/src/static_build

# Drop root privileges before running collectstatic so generated staticfiles belong to appuser.
USER appuser

RUN DJANGO_SECRET_KEY=build-placeholder \
    DATABASE_URL=sqlite:///:memory: \
    REDIS_URL=redis://localhost:6379/0 \
    python src/manage.py collectstatic --noinput

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz/', timeout=3)"]

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-", "--error-logfile", "-"]
