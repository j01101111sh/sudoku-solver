"""Unit tests for healthz, readyz, cache round-trip, and custom user model."""

from __future__ import annotations

import logging
import secrets
from typing import NoReturn

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import Client

from accounts.models import User


def test_healthz_returns_ok(client: Client) -> None:
    """Verify GET /healthz/ returns HTTP 200 with a JSON ok status."""
    response = client.get("/healthz/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_rejects_post(client: Client) -> None:
    """Verify POST /healthz/ returns HTTP 405 Method Not Allowed."""
    response = client.post("/healthz/")
    assert response.status_code == 405


@pytest.mark.django_db
def test_readyz_returns_ok_when_dependencies_healthy(client: Client) -> None:
    """Verify GET /readyz/ returns HTTP 200 when database and cache are reachable."""
    response = client.get("/readyz/")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"database": "ok", "cache": "ok"},
    }


@pytest.mark.django_db
def test_readyz_returns_503_when_database_fails(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify GET /readyz/ returns HTTP 503 and logs an error on database failure."""

    def _fail_db() -> NoReturn:
        msg = "database unreachable"
        raise RuntimeError(msg)

    monkeypatch.setattr(connection, "ensure_connection", _fail_db)

    with caplog.at_level(logging.ERROR, logger="config.views"):
        response = client.get("/readyz/")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"database": "error", "cache": "ok"},
    }
    assert any("Readiness probe failed for database" in rec.message for rec in caplog.records)


@pytest.mark.django_db
def test_readyz_returns_503_when_cache_raises(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify GET /readyz/ returns HTTP 503 and logs an error on cache exception."""

    def _fail_cache_set(*_args: object, **_kwargs: object) -> NoReturn:
        msg = "redis unavailable"
        raise ConnectionError(msg)

    monkeypatch.setattr(cache, "set", _fail_cache_set)

    with caplog.at_level(logging.ERROR, logger="config.views"):
        response = client.get("/readyz/")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"database": "ok", "cache": "error"},
    }
    assert any("Readiness probe failed for cache" in rec.message for rec in caplog.records)


@pytest.mark.django_db
def test_readyz_returns_503_when_cache_value_mismatches(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify GET /readyz/ returns HTTP 503 if cache round-trip returns wrong value."""
    monkeypatch.setattr(cache, "get", lambda *_args, **_kwargs: "stale-value")

    with caplog.at_level(logging.ERROR, logger="config.views"):
        response = client.get("/readyz/")

    assert response.status_code == 503
    assert response.json()["checks"]["cache"] == "error"
    assert any("mismatched value" in rec.message for rec in caplog.records)


def test_cache_round_trip() -> None:
    """Verify configured Django cache backend stores and retrieves values cleanly."""
    key = f"test:cache:{secrets.token_hex(8)}"
    expected = secrets.token_hex(12)
    cache.set(key, expected, timeout=30)
    try:
        assert cache.get(key) == expected
    finally:
        cache.delete(key)


@pytest.mark.django_db
def test_custom_user_model_is_active_and_persists() -> None:
    """Verify AUTH_USER_MODEL resolves to accounts.User and persists records."""
    user_model = get_user_model()
    assert user_model is User

    created = user_model.objects.create_user(
        username=f"solver_{secrets.token_hex(4)}",
        email="solver@example.com",
        password=secrets.token_urlsafe(16),
    )
    assert created.pk is not None
    assert user_model.objects.filter(pk=created.pk).exists()
