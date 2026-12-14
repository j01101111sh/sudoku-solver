"""Automated test Django 6.0 settings using ImmediateBackend and CI-ready DB/Redis."""

from __future__ import annotations

import os
import secrets
from urllib.parse import urlsplit, urlunsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

from config.settings.base import *  # noqa: F403
from config.settings.base import (
    STORAGES as _BASE_STORAGES,
)
from config.settings.base import (
    TASK_QUEUES,
)

DEBUG = False
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(48)
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

_TEST_DATABASE_URL = os.environ.get("DATABASE_URL")
if _TEST_DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(_TEST_DATABASE_URL, conn_max_age=0),
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        },
    }

_REDIS_DATABASE_COUNT = 16


def _redis_url_for_xdist_worker(redis_url: str, worker_id: str | None) -> str:
    """Give each pytest-xdist worker its own Redis logical database.

    Tests call ``cache.clear()``, which issues ``FLUSHDB`` on Redis. A key prefix
    does not survive that, so parallel workers sharing one database would wipe
    each other's rate-limit counters and cached values mid-test.

    Args:
        redis_url: Base Redis URL, optionally ending in a database number.
        worker_id: Value of ``PYTEST_XDIST_WORKER`` (``gw0``, ``gw1``, ...), or
            ``None`` when tests run serially.

    Returns:
        The Redis URL pointing at the database reserved for this worker.

    Raises:
        ImproperlyConfigured: If the worker needs a database beyond Redis's
            default 16.
    """
    if not worker_id:
        return redis_url
    parsed = urlsplit(redis_url)
    base_db = int(parsed.path.lstrip("/") or 0)
    worker_db = base_db + int(worker_id.removeprefix("gw"))
    if worker_db >= _REDIS_DATABASE_COUNT:
        msg = (
            f"pytest-xdist worker {worker_id} needs Redis database {worker_db}, but Redis "
            f"only has {_REDIS_DATABASE_COUNT}. Run with fewer workers (e.g. `-n 8`)."
        )
        raise ImproperlyConfigured(msg)
    return urlunsplit(parsed._replace(path=f"/{worker_db}"))


_TEST_REDIS_URL = os.environ.get("REDIS_URL")
if _TEST_REDIS_URL:
    _TEST_REDIS_URL = _redis_url_for_xdist_worker(
        _TEST_REDIS_URL, os.environ.get("PYTEST_XDIST_WORKER")
    )
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": _TEST_REDIS_URL,
        },
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sudoku-solver-test-cache",
        },
    }

STORAGES = {
    **_BASE_STORAGES,
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# Tests never run collectstatic, so STATIC_ROOT doesn't exist and WhiteNoise warns
# "No directory at: .../staticfiles/" every time the test client builds the middleware.
# Autorefresh looks files up per request instead of scanning STATIC_ROOT at startup.
WHITENOISE_AUTOREFRESH = True

TASKS = {
    "default": {
        "BACKEND": "django.tasks.backends.immediate.ImmediateBackend",
        "QUEUES": TASK_QUEUES,
    },
}

VITE_DEV_MODE = False
