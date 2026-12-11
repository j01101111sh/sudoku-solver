"""Redis-backed sliding-window rate limiting and concurrent job cap services."""

from __future__ import annotations

import hashlib
import logging
import math
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render

from config.logging_utils import sanitize_log_value

__all__ = [
    "DEFAULT_ASYNC_JOB_RATE_LIMIT",
    "DEFAULT_MAX_CONCURRENT_JOBS",
    "DEFAULT_RATE_LIMIT_WINDOW_SECONDS",
    "DEFAULT_SOLVE_RATE_LIMIT",
    "RateLimitDecision",
    "acquire_concurrent_job_slot",
    "build_rate_limited_response",
    "check_rate_limit",
    "get_client_identifier",
    "release_concurrent_job_slot",
]

logger = logging.getLogger(__name__)

DEFAULT_SOLVE_RATE_LIMIT: int = 30
DEFAULT_ASYNC_JOB_RATE_LIMIT: int = 5
DEFAULT_RATE_LIMIT_WINDOW_SECONDS: int = 60
DEFAULT_MAX_CONCURRENT_JOBS: int = 2

_KEY_HASH_LENGTH = 24
_CACHE_TTL_BUFFER_SECONDS = 5


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Outcome of a sliding-window rate-limit check for a single request.

    Attributes:
        allowed: ``True`` when the request is permitted within the window.
        remaining: Number of additional requests permitted in the current window.
        limit: Configured maximum requests permitted per window.
        retry_after_seconds: Seconds until the oldest recorded request expires
            from the sliding window (``0`` when ``allowed`` is ``True``).
        current_count: Active request count in the window after evaluation.
    """

    allowed: bool
    remaining: int
    limit: int
    retry_after_seconds: int
    current_count: int


def _hash_identifier(raw_value: str) -> str:
    """Return a short deterministic SHA-256 hex digest for a client identifier.

    Args:
        raw_value: Raw source string (e.g., user primary key, session key, or IP).

    Returns:
        Lowercase hexadecimal SHA-256 prefix of length ``_KEY_HASH_LENGTH``.
    """
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()[:_KEY_HASH_LENGTH]


def _get_positive_int_setting(setting_name: str, default: int) -> int:
    """Read a positive integer setting from Django ``settings`` with fallback.

    Args:
        setting_name: Attribute name to inspect on ``django.conf.settings``.
        default: Fallback value when the setting is not configured.

    Returns:
        Configured integer value, or ``default`` when unset.

    Raises:
        ValueError: If the resolved value is not a positive integer.
    """
    value = getattr(settings, setting_name, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"Setting {setting_name} must be a positive integer, got {value!r}."
        raise ValueError(msg)
    return value


def _resolve_default_limit(scope: str) -> int:
    """Resolve the default per-window limit for a given rate-limit scope.

    Args:
        scope: Logical rate-limit bucket name (for example ``"solve"`` or
            ``"async_job"``).

    Returns:
        Configured per-window request limit for ``scope``.
    """
    normalized = scope.strip().lower()
    if normalized.startswith("async"):
        return _get_positive_int_setting("ASYNC_JOB_RATE_LIMIT", DEFAULT_ASYNC_JOB_RATE_LIMIT)
    return _get_positive_int_setting("SOLVE_RATE_LIMIT", DEFAULT_SOLVE_RATE_LIMIT)


def _normalize_key_segment(value: str, *, fallback: str) -> str:
    """Sanitize a string segment so it is safe for Redis/cache keys and logs.

    Args:
        value: Untrusted or caller-supplied key segment.
        fallback: Default value if sanitization yields an empty string.

    Returns:
        Whitespace-free single-line string suitable for cache keys.
    """
    cleaned = sanitize_log_value(value, max_length=64).replace(" ", "_")
    return cleaned or fallback


def get_client_identifier(request: HttpRequest) -> str:
    """Derive a deterministic, privacy-safe client bucket key for ``request``.

    Resolution order:
    1. Authenticated ``request.user.pk``
    2. Active ``request.session.session_key``
    3. First hop of ``X-Forwarded-For`` header, falling back to ``REMOTE_ADDR``

    All identifiers are hashed with SHA-256 so raw IP addresses and session keys
    are never persisted in Redis keys or emitted to operational logs.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        Deterministic hashed bucket identifier prefixed by source type
        (``user:<hash>``, ``session:<hash>``, or ``ip:<hash>``).
    """
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        user_pk = getattr(user, "pk", None)
        if user_pk is not None:
            return f"user:{_hash_identifier(f'user:{user_pk}')}"

    session = getattr(request, "session", None)
    session_key = getattr(session, "session_key", None) if session is not None else None
    if isinstance(session_key, str) and session_key.strip():
        return f"session:{_hash_identifier(f'session:{session_key.strip()}')}"

    forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR", "")
    first_hop = ""
    if isinstance(forwarded_for, str) and forwarded_for:
        first_hop = sanitize_log_value(forwarded_for.split(",", 1)[0], max_length=128)

    if first_hop:
        raw_ip = first_hop
    else:
        remote_addr = request.META.get("REMOTE_ADDR", "")
        raw_ip = (
            sanitize_log_value(remote_addr, max_length=128)
            if isinstance(remote_addr, str) and remote_addr
            else "unknown"
        )

    return f"ip:{_hash_identifier(f'ip:{raw_ip}')}"


def check_rate_limit(
    scope: str,
    client_id: str,
    *,
    limit: int | None = None,
    window_seconds: int | None = None,
    now: float | None = None,
) -> RateLimitDecision:
    """Evaluate and record a request against a sliding-window rate limit.

    Stores active request timestamps within ``(now - window_seconds, now]`` in
    Django's configured cache backend so the implementation works identically
    with ``RedisCache`` in production/CI and ``LocMemCache`` in unit tests.
    If the cache backend raises an exception, logs a structured ``WARNING`` and
    fails open (``allowed=True``).

    Args:
        scope: Logical endpoint or action scope (e.g. ``"solve"``, ``"async_job"``).
        client_id: Deterministic client bucket key from :func:`get_client_identifier`.
        limit: Optional per-window request cap overriding Django settings.
        window_seconds: Optional sliding-window length in seconds overriding settings.
        now: Optional Unix timestamp override for deterministic testing.

    Returns:
        A :class:`RateLimitDecision` describing allowance, remaining quota, and
        ``retry_after_seconds``.

    Raises:
        ValueError: If ``limit`` or ``window_seconds`` is not a positive integer.
    """
    effective_limit = _resolve_default_limit(scope) if limit is None else limit
    effective_window = (
        _get_positive_int_setting("RATE_LIMIT_WINDOW_SECONDS", DEFAULT_RATE_LIMIT_WINDOW_SECONDS)
        if window_seconds is None
        else window_seconds
    )
    if isinstance(effective_limit, bool) or effective_limit < 1:
        msg = f"limit must be a positive integer, got {effective_limit!r}."
        raise ValueError(msg)
    if isinstance(effective_window, bool) or effective_window < 1:
        msg = f"window_seconds must be a positive integer, got {effective_window!r}."
        raise ValueError(msg)

    current_time = time.time() if now is None else float(now)
    safe_scope = _normalize_key_segment(scope, fallback="default")
    safe_client = _normalize_key_segment(client_id, fallback="anonymous")
    cache_key = f"ratelimit:window:{safe_scope}:{safe_client}"
    cutoff = current_time - effective_window

    try:
        raw_timestamps = cache.get(cache_key)
        timestamps: list[float] = []
        if isinstance(raw_timestamps, (list, tuple)):
            timestamps = [
                float(ts)
                for ts in raw_timestamps
                if isinstance(ts, (int, float)) and not isinstance(ts, bool) and float(ts) > cutoff
            ]
        timestamps.sort()

        if len(timestamps) >= effective_limit:
            oldest = timestamps[0]
            retry_after = max(1, math.ceil(oldest + effective_window - current_time))
            cache.set(cache_key, timestamps, timeout=effective_window + _CACHE_TTL_BUFFER_SECONDS)
            logger.warning(
                "Rate limit exceeded",
                extra={
                    "event": "rate_limit_exceeded",
                    "scope": safe_scope,
                    "client_id": safe_client,
                    "limit": effective_limit,
                    "current_count": len(timestamps),
                    "retry_after_seconds": retry_after,
                },
            )
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                limit=effective_limit,
                retry_after_seconds=retry_after,
                current_count=len(timestamps),
            )

        timestamps.append(current_time)
        cache.set(cache_key, timestamps, timeout=effective_window + _CACHE_TTL_BUFFER_SECONDS)
    except Exception:
        logger.warning(
            "Rate-limit cache unavailable; failing open",
            exc_info=True,
            extra={
                "event": "rate_limit_cache_error",
                "scope": safe_scope,
                "client_id": safe_client,
                "limit": effective_limit,
            },
        )
        return RateLimitDecision(
            allowed=True,
            remaining=effective_limit,
            limit=effective_limit,
            retry_after_seconds=0,
            current_count=0,
        )

    current_count = len(timestamps)
    remaining = max(0, effective_limit - current_count)
    return RateLimitDecision(
        allowed=True,
        remaining=remaining,
        limit=effective_limit,
        retry_after_seconds=0,
        current_count=current_count,
    )


def acquire_concurrent_job_slot(
    client_id: str,
    job_token: str,
    *,
    max_concurrent: int | None = None,
    ttl_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Attempt to reserve an active background-job slot for ``client_id``.

    Tracks an active ``job_token -> expires_at`` mapping in cache, automatically
    pruning expired entries on every check. Re-acquiring with the same
    ``job_token`` refreshes its expiration timestamp. Fails open with a
    structured ``WARNING`` if the cache backend raises an exception.

    Args:
        client_id: Deterministic client bucket key from :func:`get_client_identifier`.
        job_token: Unique identifier for the queued or running background job.
        max_concurrent: Optional concurrency cap overriding ``MAX_CONCURRENT_JOBS``.
        ttl_seconds: Slot expiration TTL in seconds.
        now: Optional Unix timestamp override for deterministic testing.

    Returns:
        ``True`` if the slot was acquired (or cache failed open), ``False`` if
        the client already holds ``max_concurrent`` active job slots.

    Raises:
        ValueError: If ``max_concurrent`` or ``ttl_seconds`` is not positive, or
            ``job_token`` is empty.
    """
    effective_max = (
        _get_positive_int_setting("MAX_CONCURRENT_JOBS", DEFAULT_MAX_CONCURRENT_JOBS)
        if max_concurrent is None
        else max_concurrent
    )
    if isinstance(effective_max, bool) or effective_max < 1:
        msg = f"max_concurrent must be a positive integer, got {effective_max!r}."
        raise ValueError(msg)
    if isinstance(ttl_seconds, bool) or ttl_seconds < 1:
        msg = f"ttl_seconds must be a positive integer, got {ttl_seconds!r}."
        raise ValueError(msg)
    if not job_token.strip():
        msg = "job_token must be a non-empty string."
        raise ValueError(msg)

    current_time = time.time() if now is None else float(now)
    safe_client = _normalize_key_segment(client_id, fallback="anonymous")
    safe_token = sanitize_log_value(job_token, max_length=128)
    cache_key = f"ratelimit:concurrent_jobs:{safe_client}"

    try:
        raw_slots = cache.get(cache_key)
        active_slots: dict[str, float] = {}
        if isinstance(raw_slots, dict):
            for token, expires_at in raw_slots.items():
                if (
                    isinstance(token, str)
                    and isinstance(expires_at, (int, float))
                    and not isinstance(expires_at, bool)
                    and float(expires_at) > current_time
                ):
                    active_slots[token] = float(expires_at)

        if safe_token in active_slots:
            active_slots[safe_token] = current_time + ttl_seconds
            cache.set(cache_key, active_slots, timeout=ttl_seconds + _CACHE_TTL_BUFFER_SECONDS)
            return True

        if len(active_slots) >= effective_max:
            remaining_ttl = max(1, math.ceil(max(active_slots.values()) - current_time))
            cache.set(cache_key, active_slots, timeout=remaining_ttl + _CACHE_TTL_BUFFER_SECONDS)
            logger.warning(
                "Concurrent job limit exceeded",
                extra={
                    "event": "concurrent_job_limit_exceeded",
                    "client_id": safe_client,
                    "max_concurrent": effective_max,
                    "active_count": len(active_slots),
                },
            )
            return False

        active_slots[safe_token] = current_time + ttl_seconds
        cache.set(cache_key, active_slots, timeout=ttl_seconds + _CACHE_TTL_BUFFER_SECONDS)
    except Exception:
        logger.warning(
            "Concurrent job slot cache unavailable; failing open",
            exc_info=True,
            extra={
                "event": "concurrent_job_cache_error",
                "client_id": safe_client,
                "max_concurrent": effective_max,
            },
        )
        return True

    return True


def release_concurrent_job_slot(
    client_id: str,
    job_token: str,
    *,
    now: float | None = None,
) -> None:
    """Release a previously acquired background-job slot for ``client_id``.

    Swallows cache backend errors after logging a structured ``WARNING`` so
    worker teardown never fails due to transient cache outages.

    Args:
        client_id: Deterministic client bucket key from :func:`get_client_identifier`.
        job_token: Unique identifier for the completed or cancelled job.
        now: Optional Unix timestamp override for deterministic testing.
    """
    current_time = time.time() if now is None else float(now)
    safe_client = _normalize_key_segment(client_id, fallback="anonymous")
    safe_token = sanitize_log_value(job_token, max_length=128)
    cache_key = f"ratelimit:concurrent_jobs:{safe_client}"

    try:
        raw_slots = cache.get(cache_key)
        if not isinstance(raw_slots, dict):
            return

        active_slots: dict[str, float] = {
            token: float(expires_at)
            for token, expires_at in raw_slots.items()
            if isinstance(token, str)
            and token != safe_token
            and isinstance(expires_at, (int, float))
            and not isinstance(expires_at, bool)
            and float(expires_at) > current_time
        }
        if not active_slots:
            cache.delete(cache_key)
            return

        remaining_ttl = max(1, math.ceil(max(active_slots.values()) - current_time))
        cache.set(cache_key, active_slots, timeout=remaining_ttl + _CACHE_TTL_BUFFER_SECONDS)
    except Exception:
        logger.warning(
            "Failed to release concurrent job slot due to cache error",
            exc_info=True,
            extra={
                "event": "concurrent_job_release_cache_error",
                "client_id": safe_client,
            },
        )


def build_rate_limited_response(
    request: HttpRequest,
    decision: RateLimitDecision,
    *,
    detail: str | None = None,
) -> HttpResponse:
    """Construct an HTTP 429 Too Many Requests response with ``Retry-After``.

    Returns a CSP-safe HTML alert fragment when ``X-Partial-Request: true`` is
    present on ``request``; otherwise returns a structured JSON error payload.

    Args:
        request: Incoming Django HTTP request.
        decision: Denied :class:`RateLimitDecision` containing ``retry_after_seconds``.
        detail: Optional human-readable explanation message.

    Returns:
        An HTTP 429 :class:`HttpResponse` or :class:`JsonResponse` with the
        ``Retry-After`` header set.
    """
    retry_after = max(1, decision.retry_after_seconds)
    unit = "second" if retry_after == 1 else "seconds"
    message = detail or f"Too many requests. Please wait {retry_after} {unit} and try again."

    is_partial = request.headers.get("X-Partial-Request", "").strip().lower() == "true"
    if is_partial:
        response: HttpResponse = render(
            request,
            "puzzles/_rate_limit_banner.html",
            {
                "decision": decision,
                "retry_after_seconds": retry_after,
                "detail": message,
            },
            status=429,
        )
    else:
        response = JsonResponse(
            {
                "error": "rate_limit_exceeded",
                "detail": message,
                "retry_after": retry_after,
            },
            status=429,
        )

    response["Retry-After"] = str(retry_after)
    return response
