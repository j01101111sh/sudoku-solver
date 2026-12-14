"""Unit tests for environment settings helpers and local/production settings modules."""

from __future__ import annotations

import importlib
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured

from config.settings.base import build_csp_policy, env_bool, env_list
from config.settings.test import _redis_url_for_xdist_worker


def test_env_bool_and_env_list_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify env_bool and env_list handle unset, empty, and comma-separated values."""
    monkeypatch.delenv("TEST_FLAG", raising=False)
    assert env_bool("TEST_FLAG", default=True) is True
    assert env_bool("TEST_FLAG", default=False) is False

    monkeypatch.setenv("TEST_FLAG", "   ")
    assert env_bool("TEST_FLAG", default=True) is True

    monkeypatch.setenv("TEST_FLAG", "True")
    assert env_bool("TEST_FLAG", default=False) is True

    monkeypatch.setenv("TEST_FLAG", "false")
    assert env_bool("TEST_FLAG", default=True) is False

    monkeypatch.delenv("TEST_HOSTS", raising=False)
    assert env_list("TEST_HOSTS", default=("localhost",)) == ["localhost"]

    monkeypatch.setenv("TEST_HOSTS", " a.example, b.example , ")
    assert env_list("TEST_HOSTS") == ["a.example", "b.example"]


def test_build_csp_policy_with_and_without_vite_origin() -> None:
    """Verify build_csp_policy restricts origins by default and adds Vite HMR when requested."""
    strict = build_csp_policy(report_uri="/csp-report/")
    assert strict["report-uri"] == ["/csp-report/"]
    assert "http://localhost:5173" not in strict["script-src"]

    dev = build_csp_policy(vite_dev_origin="http://localhost:5173/")
    assert "report-uri" not in dev
    assert "http://localhost:5173" in dev["script-src"]
    assert "http://localhost:5173" in dev["style-src"]
    assert "http://localhost:5173" in dev["connect-src"]
    assert "ws://localhost:5173" in dev["connect-src"]


def test_local_settings_enables_vite_csp_only_when_vite_dev_mode_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify config.settings.local adds Vite dev origin to CSP only in VITE_DEV_MODE."""
    monkeypatch.setenv("VITE_DEV_MODE", "false")
    monkeypatch.setenv("VITE_DEV_SERVER_URL", "http://localhost:5173")

    sys.modules.pop("config.settings.local", None)
    local_strict = importlib.import_module("config.settings.local")
    assert local_strict.DEBUG is True
    assert "http://localhost:5173" not in local_strict.SECURE_CSP["script-src"]

    monkeypatch.setenv("VITE_DEV_MODE", "true")
    sys.modules.pop("config.settings.local", None)
    local_dev = importlib.import_module("config.settings.local")
    assert local_dev.DEBUG is True
    assert "http://localhost:5173" in local_dev.SECURE_CSP["script-src"]
    assert "ws://localhost:5173" in local_dev.SECURE_CSP["connect-src"]
    sys.modules.pop("config.settings.local", None)


def test_prod_settings_requires_secret_key_and_enforces_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify config.settings.prod fails without DJANGO_SECRET_KEY and hardens security."""
    monkeypatch.delenv("DJANGO_SECRET_KEY", raising=False)
    sys.modules.pop("config.settings.prod", None)
    with pytest.raises(ImproperlyConfigured, match="DJANGO_SECRET_KEY"):
        importlib.import_module("config.settings.prod")

    monkeypatch.setenv("DJANGO_SECRET_KEY", "test-production-placeholder-key")
    monkeypatch.setenv("ALLOWED_HOSTS", "sudoku.example,www.sudoku.example")
    sys.modules.pop("config.settings.prod", None)
    prod_mod = importlib.import_module("config.settings.prod")

    assert prod_mod.DEBUG is False
    assert prod_mod.VITE_DEV_MODE is False
    assert prod_mod.ALLOWED_HOSTS == ["sudoku.example", "www.sudoku.example"]
    assert prod_mod.SECURE_SSL_REDIRECT is True
    assert r"^healthz/$" in prod_mod.SECURE_REDIRECT_EXEMPT
    assert prod_mod.X_FRAME_OPTIONS == "DENY"
    sys.modules.pop("config.settings.prod", None)


@pytest.mark.parametrize(
    ("redis_url", "worker_id", "expected"),
    [
        ("redis://localhost:6379/0", None, "redis://localhost:6379/0"),
        ("redis://localhost:6379/0", "", "redis://localhost:6379/0"),
        ("redis://localhost:6379/0", "gw0", "redis://localhost:6379/0"),
        ("redis://localhost:6379/0", "gw3", "redis://localhost:6379/3"),
        ("redis://localhost:6379", "gw2", "redis://localhost:6379/2"),
        ("redis://:pw@cache:6379/4", "gw1", "redis://:pw@cache:6379/5"),
    ],
)
def test_redis_url_for_xdist_worker_assigns_one_database_per_worker(
    redis_url: str, worker_id: str | None, expected: str
) -> None:
    """Verify each xdist worker gets its own Redis database, offset from the base URL's."""
    assert _redis_url_for_xdist_worker(redis_url, worker_id) == expected


def test_redis_url_for_xdist_worker_rejects_database_beyond_redis_default_count() -> None:
    """Verify a worker that would need Redis database 16 or higher fails loudly."""
    with pytest.raises(ImproperlyConfigured, match="gw15"):
        _redis_url_for_xdist_worker("redis://localhost:6379/1", "gw15")
