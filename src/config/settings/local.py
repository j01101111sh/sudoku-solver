"""Local development Django 6.0 settings with optional Vite HMR CSP support."""

from __future__ import annotations

import os
import secrets

from config.settings.base import *  # noqa: F403
from config.settings.base import (
    CSP_REPORT_ONLY,
    CSP_REPORT_URI,
    build_csp_policy,
    env_bool,
    env_list,
)
from config.settings.base import (
    STORAGES as _BASE_STORAGES,
)

DEBUG = env_bool("DJANGO_DEBUG", default=True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(48)
ALLOWED_HOSTS = env_list(
    "ALLOWED_HOSTS",
    default=("localhost", "127.0.0.1", "[::1]"),
)

STORAGES = {
    **_BASE_STORAGES,
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

VITE_DEV_MODE = env_bool("VITE_DEV_MODE", default=False)
VITE_DEV_SERVER_URL = os.environ.get("VITE_DEV_SERVER_URL", "http://localhost:5173").rstrip("/")

if VITE_DEV_MODE:
    _LOCAL_CSP_POLICY = build_csp_policy(
        report_uri=CSP_REPORT_URI or None,
        vite_dev_origin=VITE_DEV_SERVER_URL,
    )
    SECURE_CSP = {} if CSP_REPORT_ONLY else _LOCAL_CSP_POLICY
    SECURE_CSP_REPORT_ONLY = _LOCAL_CSP_POLICY if CSP_REPORT_ONLY else {}
