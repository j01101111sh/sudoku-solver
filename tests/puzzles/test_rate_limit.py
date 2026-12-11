"""Unit tests for sliding-window rate limiting, concurrent job caps, and payload guards."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import RequestFactory, override_settings

from puzzles.services.guards import (
    MAX_PUZZLE_PAYLOAD_BYTES,
    ParsedPuzzlePayload,
    parse_and_validate_puzzle_request,
)
from puzzles.services.rate_limit import (
    RateLimitDecision,
    acquire_concurrent_job_slot,
    build_rate_limited_response,
    check_rate_limit,
    get_client_identifier,
    release_concurrent_job_slot,
)
from sudoku_engine.models import PuzzleVariant
from tests.sudoku_engine.fixtures import CLASSIC_EASY, KILLER_EASY_ZERO_GIVENS

_SCRIPT_TAG_RE = re.compile(r"<script\b", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b", re.IGNORECASE)
_INLINE_STYLE_ATTR_RE = re.compile(r"\sstyle\s*=", re.IGNORECASE)
_INLINE_EVENT_ATTR_RE = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after every test."""
    cache.clear()
    yield
    cache.clear()


def _assert_csp_safe_html(html: str) -> None:
    """Assert that an HTML fragment contains zero inline scripts, styles, or handlers."""
    assert _SCRIPT_TAG_RE.search(html) is None
    assert _STYLE_TAG_RE.search(html) is None
    assert _INLINE_STYLE_ATTR_RE.search(html) is None
    assert _INLINE_EVENT_ATTR_RE.search(html) is None


# ---------------------------------------------------------------------------
# Client identifier derivation
# ---------------------------------------------------------------------------


def test_get_client_identifier_prefers_authenticated_user(rf: RequestFactory) -> None:
    """Verify authenticated requests derive a deterministic hashed user bucket."""
    request_one: Any = rf.post("/api/solve/")
    request_one.user = SimpleNamespace(is_authenticated=True, pk=42)
    request_two: Any = rf.post("/api/solve/", REMOTE_ADDR="203.0.113.99")
    request_two.user = SimpleNamespace(is_authenticated=True, pk=42)

    ident_one = get_client_identifier(request_one)
    ident_two = get_client_identifier(request_two)

    assert ident_one == ident_two
    assert ident_one.startswith("user:")
    assert "42" not in ident_one


def test_get_client_identifier_uses_session_key_for_anonymous_user(rf: RequestFactory) -> None:
    """Verify anonymous requests with an active session derive a hashed session bucket."""
    request: Any = rf.post("/api/solve/", REMOTE_ADDR="198.51.100.7")
    request.user = SimpleNamespace(is_authenticated=False, pk=None)
    request.session = SimpleNamespace(session_key="secret-session-token-123")

    ident = get_client_identifier(request)

    assert ident.startswith("session:")
    assert "secret-session-token-123" not in ident
    assert "198.51.100.7" not in ident


def test_get_client_identifier_hashes_x_forwarded_for_first_hop(rf: RequestFactory) -> None:
    """Verify X-Forwarded-For first hop is hashed and never leaks raw IP addresses."""
    request_a = rf.post(
        "/api/solve/",
        HTTP_X_FORWARDED_FOR="203.0.113.10, 10.0.0.1",
        REMOTE_ADDR="127.0.0.1",
    )
    request_b = rf.post(
        "/api/solve/",
        HTTP_X_FORWARDED_FOR="203.0.113.10, 10.0.0.2",
        REMOTE_ADDR="127.0.0.1",
    )
    request_c = rf.post("/api/solve/", REMOTE_ADDR="198.51.100.55")

    ident_a = get_client_identifier(request_a)
    ident_b = get_client_identifier(request_b)
    ident_c = get_client_identifier(request_c)

    assert ident_a == ident_b
    assert ident_a != ident_c
    assert ident_a.startswith("ip:")
    assert "203.0.113.10" not in ident_a
    assert "198.51.100.55" not in ident_c


# ---------------------------------------------------------------------------
# Sliding-window rate limiting
# ---------------------------------------------------------------------------


def test_check_rate_limit_sliding_window_allowance_exhaustion_and_expiry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify sliding-window allowance, exact retry_after on exhaustion, and expiry."""
    caplog.set_level(logging.WARNING, logger="puzzles.services.rate_limit")

    d1 = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1000.0)
    d2 = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1010.0)
    d3 = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1020.0)

    assert d1 == RateLimitDecision(
        allowed=True, remaining=2, limit=3, retry_after_seconds=0, current_count=1
    )
    assert d2 == RateLimitDecision(
        allowed=True, remaining=1, limit=3, retry_after_seconds=0, current_count=2
    )
    assert d3 == RateLimitDecision(
        allowed=True, remaining=0, limit=3, retry_after_seconds=0, current_count=3
    )

    # At t=1025.2, oldest timestamp is 1000.0; window expires at 1060.0 -> ceil(34.8) == 35s.
    denied = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1025.2)
    assert denied == RateLimitDecision(
        allowed=False, remaining=0, limit=3, retry_after_seconds=35, current_count=3
    )
    assert any(
        record.levelno == logging.WARNING and getattr(record, "event", "") == "rate_limit_exceeded"
        for record in caplog.records
    )

    # At t=1060.0, the t=1000.0 request has fallen out of the 60s window.
    recovered = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1060.0)
    assert recovered == RateLimitDecision(
        allowed=True, remaining=0, limit=3, retry_after_seconds=0, current_count=3
    )

    # At t=1120.1, all prior timestamps have expired.
    fresh = check_rate_limit("solve", "ip:abc", limit=3, window_seconds=60, now=1120.1)
    assert fresh == RateLimitDecision(
        allowed=True, remaining=2, limit=3, retry_after_seconds=0, current_count=1
    )


@override_settings(
    SOLVE_RATE_LIMIT=2,
    ASYNC_JOB_RATE_LIMIT=1,
    RATE_LIMIT_WINDOW_SECONDS=30,
)
def test_check_rate_limit_honors_django_settings_overrides() -> None:
    """Verify default scope limits and window duration read from Django settings."""
    assert check_rate_limit("solve", "user:1", now=500.0).allowed is True
    assert check_rate_limit("solve", "user:1", now=501.0).allowed is True
    solve_denied = check_rate_limit("solve", "user:1", now=502.0)
    assert solve_denied.allowed is False
    assert solve_denied.limit == 2
    assert solve_denied.retry_after_seconds == 28

    assert check_rate_limit("async_job", "user:1", now=500.0).allowed is True
    async_denied = check_rate_limit("async_job", "user:1", now=505.0)
    assert async_denied.allowed is False
    assert async_denied.limit == 1
    assert async_denied.retry_after_seconds == 25


def test_check_rate_limit_fails_open_and_logs_warning_on_cache_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify transient cache failures log a WARNING and fail open."""
    caplog.set_level(logging.WARNING, logger="puzzles.services.rate_limit")

    with patch("puzzles.services.rate_limit.cache.get", side_effect=RuntimeError("redis down")):
        decision = check_rate_limit("solve", "ip:xyz", limit=5, window_seconds=60, now=2000.0)

    assert decision == RateLimitDecision(
        allowed=True, remaining=5, limit=5, retry_after_seconds=0, current_count=0
    )
    assert any(
        record.levelno == logging.WARNING
        and getattr(record, "event", "") == "rate_limit_cache_error"
        for record in caplog.records
    )


# ---------------------------------------------------------------------------
# Concurrent background-job slot caps
# ---------------------------------------------------------------------------


def test_concurrent_job_slots_acquire_cap_release_and_ttl_expiry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify concurrent job slots enforce caps, support release, and expire by TTL."""
    caplog.set_level(logging.WARNING, logger="puzzles.services.rate_limit")

    assert acquire_concurrent_job_slot(
        "user:a", "job-1", max_concurrent=2, ttl_seconds=60, now=100.0
    )
    assert acquire_concurrent_job_slot(
        "user:a", "job-2", max_concurrent=2, ttl_seconds=60, now=105.0
    )
    # Re-acquiring an existing token is idempotent.
    assert acquire_concurrent_job_slot(
        "user:a", "job-1", max_concurrent=2, ttl_seconds=60, now=110.0
    )
    # Third distinct job exceeds cap.
    assert (
        acquire_concurrent_job_slot("user:a", "job-3", max_concurrent=2, ttl_seconds=60, now=115.0)
        is False
    )
    assert any(
        record.levelno == logging.WARNING
        and getattr(record, "event", "") == "concurrent_job_limit_exceeded"
        for record in caplog.records
    )

    # Releasing job-2 frees a slot immediately.
    release_concurrent_job_slot("user:a", "job-2", now=120.0)
    assert acquire_concurrent_job_slot(
        "user:a", "job-3", max_concurrent=2, ttl_seconds=60, now=120.0
    )

    # After job-1 (expires at 170.0) and job-3 (expires at 180.0) expire, slots reopen.
    assert acquire_concurrent_job_slot(
        "user:a", "job-4", max_concurrent=2, ttl_seconds=60, now=181.0
    )
    assert acquire_concurrent_job_slot(
        "user:a", "job-5", max_concurrent=2, ttl_seconds=60, now=181.0
    )


@override_settings(MAX_CONCURRENT_JOBS=1)
def test_concurrent_job_slot_respects_settings_and_fails_open_on_cache_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify MAX_CONCURRENT_JOBS setting override and graceful cache failure handling."""
    caplog.set_level(logging.WARNING, logger="puzzles.services.rate_limit")

    assert acquire_concurrent_job_slot("user:b", "job-1", now=300.0) is True
    assert acquire_concurrent_job_slot("user:b", "job-2", now=301.0) is False

    with patch("puzzles.services.rate_limit.cache.get", side_effect=OSError("cache offline")):
        assert acquire_concurrent_job_slot("user:b", "job-3", now=302.0) is True
        release_concurrent_job_slot("user:b", "job-1", now=303.0)

    events = {getattr(record, "event", "") for record in caplog.records}
    assert "concurrent_job_cache_error" in events
    assert "concurrent_job_release_cache_error" in events


# ---------------------------------------------------------------------------
# HTTP 429 rate-limited responses (JSON & HTML partial)
# ---------------------------------------------------------------------------


def test_build_rate_limited_response_json(rf: RequestFactory) -> None:
    """Verify JSON requests receive HTTP 429 with Retry-After and error payload."""
    request = rf.post("/api/solve/")
    decision = RateLimitDecision(
        allowed=False,
        remaining=0,
        limit=30,
        retry_after_seconds=17,
        current_count=30,
    )

    response = build_rate_limited_response(request, decision)

    assert response.status_code == 429
    assert response["Retry-After"] == "17"
    body = json.loads(response.content.decode("utf-8"))
    assert body["error"] == "rate_limit_exceeded"
    assert body["retry_after"] == 17
    assert "17 seconds" in body["detail"]


def test_build_rate_limited_response_partial_html_is_csp_safe(rf: RequestFactory) -> None:
    """Verify X-Partial-Request: true renders the CSP-safe alert banner with HTTP 429."""
    request = rf.post("/api/solve/", headers={"X-Partial-Request": "true"})
    decision = RateLimitDecision(
        allowed=False,
        remaining=0,
        limit=5,
        retry_after_seconds=12,
        current_count=5,
    )

    response = build_rate_limited_response(request, decision)

    assert response.status_code == 429
    assert response["Retry-After"] == "12"
    html = response.content.decode("utf-8")
    assert 'role="alert"' in html
    assert "data-rate-limit-banner" in html
    assert 'data-retry-after="12"' in html
    assert "Retry in 12s" in html
    _assert_csp_safe_html(html)


# ---------------------------------------------------------------------------
# Payload size & Sudoku validation guards
# ---------------------------------------------------------------------------


def test_parse_and_validate_puzzle_request_accepts_valid_classic_and_killer(
    rf: RequestFactory,
) -> None:
    """Verify valid Classic and Killer JSON payloads are parsed and validated."""
    classic_request = rf.post(
        "/api/solve/",
        data=json.dumps(CLASSIC_EASY.to_dict()),
        content_type="application/json",
    )
    classic_parsed, classic_error = parse_and_validate_puzzle_request(classic_request)

    assert classic_error is None
    assert isinstance(classic_parsed, ParsedPuzzlePayload)
    assert classic_parsed.puzzle.variant is PuzzleVariant.CLASSIC
    assert classic_parsed.puzzle.grid == CLASSIC_EASY.grid

    killer_request = rf.post(
        "/api/solve/",
        data=json.dumps(KILLER_EASY_ZERO_GIVENS.to_dict()),
        content_type="application/json",
    )
    killer_parsed, killer_error = parse_and_validate_puzzle_request(killer_request)

    assert killer_error is None
    assert isinstance(killer_parsed, ParsedPuzzlePayload)
    assert killer_parsed.puzzle.variant is PuzzleVariant.KILLER
    assert len(killer_parsed.puzzle.cages) == len(KILLER_EASY_ZERO_GIVENS.cages)


def test_parse_and_validate_puzzle_request_rejects_oversized_content_length(
    rf: RequestFactory,
) -> None:
    """Verify oversized Content-Length headers are rejected with HTTP 413."""
    request = rf.post(
        "/api/solve/",
        data=b"{}",
        content_type="application/json",
        CONTENT_LENGTH=str(MAX_PUZZLE_PAYLOAD_BYTES + 1),
    )

    parsed, error_response = parse_and_validate_puzzle_request(request)

    assert parsed is None
    assert error_response is not None
    assert error_response.status_code == 413
    assert json.loads(error_response.content.decode("utf-8"))["error"] == "payload_too_large"


@override_settings(MAX_PUZZLE_PAYLOAD_BYTES=128)
def test_parse_and_validate_puzzle_request_rejects_oversized_body(rf: RequestFactory) -> None:
    """Verify oversized request bodies are rejected with HTTP 413 even without header."""
    oversized = json.dumps({"grid": "0" * 200}).encode("utf-8")
    request = rf.post("/api/solve/", data=oversized, content_type="application/json")
    _ = request.body
    request.META.pop("CONTENT_LENGTH", None)

    parsed, error_response = parse_and_validate_puzzle_request(request)

    assert parsed is None
    assert error_response is not None
    assert error_response.status_code == 413


def test_parse_and_validate_puzzle_request_rejects_malformed_inputs(rf: RequestFactory) -> None:
    """Verify invalid Content-Length, empty body, bad JSON, and non-dict return HTTP 400."""
    bad_header_req = rf.post(
        "/api/solve/",
        data=b"{}",
        content_type="application/json",
        CONTENT_LENGTH="not-a-number",
    )
    _, bad_header_resp = parse_and_validate_puzzle_request(bad_header_req)
    assert bad_header_resp is not None
    assert bad_header_resp.status_code == 400

    empty_req = rf.post("/api/solve/", data=b"", content_type="application/json")
    _, empty_resp = parse_and_validate_puzzle_request(empty_req)
    assert empty_resp is not None
    assert empty_resp.status_code == 400

    malformed_req = rf.post("/api/solve/", data=b"{not json", content_type="application/json")
    _, malformed_resp = parse_and_validate_puzzle_request(malformed_req)
    assert malformed_resp is not None
    assert malformed_resp.status_code == 400
    assert json.loads(malformed_resp.content.decode("utf-8"))["error"] == "invalid_json"

    list_req = rf.post("/api/solve/", data=b"[1, 2, 3]", content_type="application/json")
    _, list_resp = parse_and_validate_puzzle_request(list_req)
    assert list_resp is not None
    assert list_resp.status_code == 400
    assert json.loads(list_resp.content.decode("utf-8"))["error"] == "invalid_payload"


def test_parse_and_validate_puzzle_request_rejects_invalid_classic_and_killer_puzzles(
    rf: RequestFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify invalid Classic grids and Killer cages fail with HTTP 400 before solving."""
    caplog.set_level(logging.WARNING, logger="puzzles.services.guards")

    # Duplicate digit '5' in row 1.
    bad_classic_req = rf.post(
        "/api/solve/",
        data=json.dumps({"variant": "classic", "grid": "55" + "0" * 79}),
        content_type="application/json",
    )
    classic_parsed, classic_resp = parse_and_validate_puzzle_request(bad_classic_req)

    assert classic_parsed is None
    assert classic_resp is not None
    assert classic_resp.status_code == 400
    classic_body = json.loads(classic_resp.content.decode("utf-8"))
    assert classic_body["error"] == "invalid_puzzle"
    assert classic_body["details"]

    # Non-contiguous Killer cage and incomplete coverage.
    bad_killer_req = rf.post(
        "/api/solve/",
        data=json.dumps(
            {
                "variant": "killer",
                "cages": [{"cells": [[0, 0], [8, 8]], "target_sum": 10}],
            }
        ),
        content_type="application/json",
        headers={"X-Partial-Request": "true"},
    )
    killer_parsed, killer_resp = parse_and_validate_puzzle_request(bad_killer_req)

    assert killer_parsed is None
    assert killer_resp is not None
    assert killer_resp.status_code == 400
    html = killer_resp.content.decode("utf-8")
    assert 'role="alert"' in html
    assert "data-puzzle-error-banner" in html
    assert "not orthogonally contiguous" in html
    _assert_csp_safe_html(html)
    assert any(
        getattr(record, "event", "") == "puzzle_validation_failed" for record in caplog.records
    )
