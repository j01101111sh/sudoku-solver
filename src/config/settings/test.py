"""Automated test Django 6.0 settings using ImmediateBackend and CI-ready DB/Redis."""

from __future__ import annotations

import os
import secrets

import dj_database_url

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

_TEST_REDIS_URL = os.environ.get("REDIS_URL")
if _TEST_REDIS_URL:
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

TASKS = {
    "default": {
        "BACKEND": "django.tasks.backends.immediate.ImmediateBackend",
        "QUEUES": TASK_QUEUES,
    },
}

VITE_DEV_MODE = False
