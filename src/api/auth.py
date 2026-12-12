"""API key authentication and tiered Redis sliding-window rate limiting."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

from django.conf import settings
from django.http import HttpRequest, JsonResponse

from api.models import APIKey
from api.problem import problem_response
from puzzles.services.rate_limit import (
    RateLimitDecision,
    check_rate_limit,
    get_client_identifier,
)

__all__ = [
    "ANONYMOUS_API_RATE_LIMIT",
    "API_RATE_LIMIT_SCOPE",
    "APIAuthContext",
    "attach_rate_limit_headers",
    "authenticate_and_rate_limit",
    "authenticate_api_request",
    "extract_api_key_header",
]

logger = logging.getLogger(__name__)

ANONYMOUS_API_RATE_LIMIT: Final[int] = 30
API_RATE_LIMIT_SCOPE: Final[str] = "api_v1"
_BEARER_PREFIX: Final[str] = "bearer "


@dataclass(frozen=True, slots=True)
class APIAuthContext:
    """Resolved authentication and rate-limit state for an API request.

    Attributes:
        api_key: Authenticated :class:`api.models.APIKey`, or ``None`` for
            anonymous callers.
        rate_limit_per_min: Effective per-minute request cap applied to the caller.
        client_id: Deterministic Redis bucket identifier used for rate limiting.
        decision: Approved :class:`RateLimitDecision` for this request.
    """

    api_key: APIKey | None
    rate_limit_per_min: int
    client_id: str
    decision: RateLimitDecision


def _get_anonymous_rate_limit() -> int:
    """Return the configured anonymous per-minute API rate limit with fallback.

    Returns:
        Positive integer limit read from ``settings.API_ANONYMOUS_RATE_LIMIT``,
        defaulting to :data:`ANONYMOUS_API_RATE_LIMIT`.
    """
    raw = getattr(settings, "API_ANONYMOUS_RATE_LIMIT", ANONYMOUS_API_RATE_LIMIT)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return ANONYMOUS_API_RATE_LIMIT


def extract_api_key_header(request: HttpRequest) -> tuple[str | None, bool]:
    """Extract a raw API key from ``Authorization: Bearer`` or ``X-API-Key``.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        A ``(raw_key, header_present)`` tuple. ``header_present`` is ``True``
        whenever the client supplied an ``Authorization`` or ``X-API-Key``
        header, even if the value is empty or malformed.
    """
    auth_header = request.headers.get("Authorization")
    if auth_header is not None:
        stripped = auth_header.strip()
        if stripped.lower().startswith(_BEARER_PREFIX):
            token = stripped[len(_BEARER_PREFIX) :].strip()
            return (token or None), True
        return None, True

    api_key_header = request.headers.get("X-API-Key")
    if api_key_header is not None:
        token = api_key_header.strip()
        return (token or None), True

    return None, False


def authenticate_api_request(
    request: HttpRequest,
) -> tuple[APIKey | None, int, JsonResponse | None]:
    """Authenticate an optional API key header and resolve the caller's rate tier.

    If no API key header is present, the request proceeds in the anonymous tier
    (default 30 requests/minute). If an API key header is supplied but is
    malformed, unknown, or revoked, returns an HTTP 401 RFC 9457 error response.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        Tuple of ``(api_key, rate_limit_per_min, error_response)``. When
        ``error_response`` is not ``None``, authentication failed and the caller
        should return ``error_response`` immediately.
    """
    raw_key, header_present = extract_api_key_header(request)
    if not header_present:
        return None, _get_anonymous_rate_limit(), None

    if not raw_key:
        logger.warning(
            "Rejected API request with malformed authentication header",
            extra={"event": "api_auth_malformed_header"},
        )
        return (
            None,
            0,
            problem_response(
                status=401,
                title="Unauthorized",
                detail="API key header is present but empty or malformed.",
                problem_type="https://sudoku-solver.dev/problems/invalid-api-key",
            ),
        )

    api_key = APIKey.authenticate(raw_key)
    if api_key is None:
        logger.warning(
            "Rejected API request with invalid or revoked API key",
            extra={"event": "api_auth_failed"},
        )
        return (
            None,
            0,
            problem_response(
                status=401,
                title="Unauthorized",
                detail="Invalid or revoked API key.",
                problem_type="https://sudoku-solver.dev/problems/invalid-api-key",
            ),
        )

    return api_key, api_key.rate_limit_per_min, None


def authenticate_and_rate_limit(
    request: HttpRequest,
    *,
    scope: str = API_RATE_LIMIT_SCOPE,
) -> tuple[APIAuthContext | None, JsonResponse | None]:
    """Authenticate ``request`` and enforce its tiered Redis sliding-window limit.

    Authenticated API keys use a dedicated ``apikey:<pk>`` rate-limit bucket
    with their configured ``rate_limit_per_min`` (default 120/min). Anonymous
    callers fall back to :func:`get_client_identifier` with the anonymous cap
    (default 30/min).

    Args:
        request: Incoming Django HTTP request.
        scope: Logical rate-limit bucket prefix (default ``"api_v1"``).

    Returns:
        A ``(auth_context, error_response)`` pair. Exactly one element is
        non-``None``: ``(APIAuthContext, None)`` when permitted, or
        ``(None, JsonResponse)`` with HTTP 401 or 429 ``application/problem+json``.
    """
    api_key, rate_limit_per_min, auth_error = authenticate_api_request(request)
    if auth_error is not None:
        return None, auth_error

    client_id = f"apikey:{api_key.pk}" if api_key is not None else get_client_identifier(request)
    decision = check_rate_limit(
        scope,
        client_id,
        limit=rate_limit_per_min,
    )
    if not decision.allowed:
        retry_after = max(1, decision.retry_after_seconds)
        unit = "second" if retry_after == 1 else "seconds"
        return (
            None,
            problem_response(
                status=429,
                title="Too Many Requests",
                detail=(
                    f"API rate limit of {decision.limit} requests per minute exceeded. "
                    f"Retry after {retry_after} {unit}."
                ),
                problem_type="https://sudoku-solver.dev/problems/rate-limit-exceeded",
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(decision.limit),
                    "X-RateLimit-Remaining": "0",
                },
            ),
        )

    return (
        APIAuthContext(
            api_key=api_key,
            rate_limit_per_min=rate_limit_per_min,
            client_id=client_id,
            decision=decision,
        ),
        None,
    )


def attach_rate_limit_headers(
    response: JsonResponse,
    auth_ctx: APIAuthContext,
) -> JsonResponse:
    """Attach standard ``X-RateLimit-*`` quota headers onto ``response``.

    Args:
        response: Outgoing successful JSON response.
        auth_ctx: Resolved :class:`APIAuthContext` containing the rate decision.

    Returns:
        The same ``response`` instance with rate-limit headers applied.
    """
    response["X-RateLimit-Limit"] = str(auth_ctx.decision.limit)
    response["X-RateLimit-Remaining"] = str(auth_ctx.decision.remaining)
    return response
