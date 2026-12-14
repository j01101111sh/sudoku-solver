"""Base Django 6.0 settings shared across all environments."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import dj_database_url
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent.parent
PROJECT_ROOT = BASE_DIR.parent


def env_bool(name: str, *, default: bool = False) -> bool:
    """Parse a boolean environment variable safely.

    Args:
        name: Environment variable key to inspect.
        default: Fallback value when the variable is unset or empty.

    Returns:
        ``True`` if the value matches a truthy token, ``False`` if it matches a
        falsy token, or ``default`` when unset.
    """
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, *, default: tuple[str, ...] = ()) -> list[str]:
    """Parse a comma-separated environment variable into a list of stripped values.

    Args:
        name: Environment variable key to inspect.
        default: Fallback sequence of values when the variable is unset.

    Returns:
        A list of non-empty trimmed strings.
    """
    raw = os.environ.get(name)
    if raw is None:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_csp_policy(
    *,
    report_uri: str | None = None,
    vite_dev_origin: str | None = None,
) -> dict[str, list[str]]:
    """Build a strict Django 6.0 Content Security Policy mapping.

    Args:
        report_uri: Optional URI path receiving browser CSP violation reports.
        vite_dev_origin: Optional Vite dev server origin (for local HMR only).

    Returns:
        A directive dictionary compatible with ``SECURE_CSP`` and
        ``SECURE_CSP_REPORT_ONLY``.
    """
    script_src: list[str] = [CSP.SELF, CSP.NONCE]
    style_src: list[str] = [CSP.SELF, CSP.NONCE]
    connect_src: list[str] = [CSP.SELF]

    if vite_dev_origin:
        origin = vite_dev_origin.rstrip("/")
        ws_origin = origin.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        script_src.append(origin)
        style_src.append(origin)
        connect_src.extend([origin, ws_origin])

    policy: dict[str, list[str]] = {
        "default-src": [CSP.SELF],
        "script-src": script_src,
        "style-src": style_src,
        "img-src": [CSP.SELF, "data:"],
        "font-src": [CSP.SELF],
        "connect-src": connect_src,
        "object-src": [CSP.NONE],
        "base-uri": [CSP.SELF],
        "frame-ancestors": [CSP.NONE],
        "form-action": [CSP.SELF],
    }
    if report_uri:
        policy["report-uri"] = [report_uri]
    return policy


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
DEBUG = env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS: list[str] = env_list("ALLOWED_HOSTS", default=("localhost", "127.0.0.1"))

INSTALLED_APPS = [
    "accounts.apps.AccountsConfig",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_rq",
    "django_tasks_rq",
    "config",
    "puzzles.apps.PuzzlesConfig",
    "api.apps.ApiConfig",
]

MIDDLEWARE = [
    "config.middleware.RequestCorrelationMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csp",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgres://postgres:postgres@localhost:5432/sudoku",
)
DATABASES: dict[str, Any] = {
    "default": dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=int(os.environ.get("DB_CONN_MAX_AGE", "60")),
        conn_health_checks=True,
    ),
}

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CACHES: dict[str, dict[str, Any]] = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    },
}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = PROJECT_ROOT / "staticfiles"
VITE_STATIC_BUILD_DIR = BASE_DIR / "static_build"
STATICFILES_DIRS: list[Path] = [VITE_STATIC_BUILD_DIR] if VITE_STATIC_BUILD_DIR.is_dir() else []
VITE_MANIFEST_PATH = VITE_STATIC_BUILD_DIR / ".vite" / "manifest.json"
VITE_DEV_MODE = env_bool("VITE_DEV_MODE", default=False)
VITE_DEV_SERVER_URL = os.environ.get("VITE_DEV_SERVER_URL", "http://localhost:5173").rstrip("/")

STORAGES: dict[str, dict[str, str]] = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Django 6.1 replaced EMAIL_BACKEND & co. with MAILERS and drops the implicit default
# mailer in Django 2028. This keeps the previous behaviour (SMTP on localhost) explicit.
MAILERS: dict[str, dict[str, Any]] = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
    },
}

CSP_REPORT_URI = os.environ.get("CSP_REPORT_URI", "/csp-report/")
CSP_REPORT_ONLY = env_bool("CSP_REPORT_ONLY", default=False)

_DEFAULT_CSP_POLICY = build_csp_policy(report_uri=CSP_REPORT_URI or None)
SECURE_CSP: dict[str, list[str]] = {} if CSP_REPORT_ONLY else _DEFAULT_CSP_POLICY
SECURE_CSP_REPORT_ONLY: dict[str, list[str]] = _DEFAULT_CSP_POLICY if CSP_REPORT_ONLY else {}

TASK_QUEUES = ["default", "solver", "generator", "ocr"]

TASKS: dict[str, dict[str, Any]] = {
    "default": {
        "BACKEND": "django_tasks_rq.RQBackend",
        "QUEUES": TASK_QUEUES,
    },
}

RQ_QUEUES: dict[str, dict[str, Any]] = {
    queue_name: {"URL": REDIS_URL} for queue_name in TASK_QUEUES
}

LOG_LEVEL = os.environ.get("DJANGO_LOG_LEVEL", "INFO").upper()

LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "correlation_id": {
            "()": "config.logging_utils.CorrelationIdFilter",
        },
    },
    "formatters": {
        "json": {
            "()": "config.logging_utils.JsonLogFormatter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["correlation_id"],
        },
    },
    "root": {
        "handlers": ["console"],
        "level": LOG_LEVEL,
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "config": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "config.security": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "sudoku_engine": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "puzzles": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "tasks": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
    },
}
