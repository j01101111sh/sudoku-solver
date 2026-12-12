"""RFC 9457 Problem Details (``application/problem+json``) response builders."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from django.http import JsonResponse

__all__ = [
    "PROBLEM_JSON_CONTENT_TYPE",
    "method_not_allowed_problem",
    "problem_response",
]

PROBLEM_JSON_CONTENT_TYPE: Final[str] = "application/problem+json"


def problem_response(
    *,
    status: int,
    title: str,
    detail: str,
    problem_type: str = "about:blank",
    errors: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JsonResponse:
    """Build an RFC 9457 ``application/problem+json`` error response.

    Args:
        status: HTTP status code (for example ``400``, ``401``, ``404``, ``405``,
            ``413``, ``429``, or ``504``).
        title: Short human-readable summary of the problem type.
        detail: Human-readable explanation specific to this occurrence.
        problem_type: URI reference identifying the problem type (defaults to
            ``"about:blank"``).
        errors: Optional list of granular validation or parameter error messages.
        headers: Optional mapping of extra HTTP response headers (such as
            ``Retry-After`` or ``Allow``).

    Returns:
        A :class:`django.http.JsonResponse` with content type
        ``application/problem+json``.
    """
    payload: dict[str, object] = {
        "type": problem_type,
        "title": title,
        "status": status,
        "detail": detail,
    }
    if errors is not None:
        payload["errors"] = list(errors)

    response = JsonResponse(
        payload,
        status=status,
        content_type=PROBLEM_JSON_CONTENT_TYPE,
    )
    if headers:
        for header_name, header_value in headers.items():
            response[header_name] = header_value
    return response


def method_not_allowed_problem(allowed_methods: Sequence[str]) -> JsonResponse:
    """Build an HTTP 405 Method Not Allowed RFC 9457 problem response.

    Args:
        allowed_methods: Sequence of allowed HTTP method names (e.g. ``["POST"]``).

    Returns:
        HTTP 405 :class:`django.http.JsonResponse` with ``Allow`` header set and
        ``application/problem+json`` content type.
    """
    allow_header = ", ".join(allowed_methods)
    return problem_response(
        status=405,
        title="Method Not Allowed",
        detail=f"This endpoint only accepts: {allow_header}.",
        problem_type="https://sudoku-solver.dev/problems/method-not-allowed",
        headers={"Allow": allow_header},
    )
