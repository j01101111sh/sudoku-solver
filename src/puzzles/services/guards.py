"""Request payload size, JSON structure, and Sudoku puzzle validation guards."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils.html import escape

from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.models import SudokuPuzzle
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "MAX_PUZZLE_PAYLOAD_BYTES",
    "ParsedPuzzlePayload",
    "parse_and_validate_puzzle_request",
]

logger = logging.getLogger(__name__)

MAX_PUZZLE_PAYLOAD_BYTES: int = 64 * 1024


@dataclass(frozen=True, slots=True)
class ParsedPuzzlePayload:
    """Validated Sudoku puzzle domain object paired with its decoded JSON mapping.

    Attributes:
        puzzle: Validated immutable :class:`SudokuPuzzle` ready for solving or queuing.
        raw_data: Decoded JSON object submitted in the HTTP request body.
    """

    puzzle: SudokuPuzzle
    raw_data: dict[str, object]


def _get_max_payload_bytes() -> int:
    """Return the maximum permitted puzzle request body size in bytes.

    Returns:
        Configured ``MAX_PUZZLE_PAYLOAD_BYTES`` setting, defaulting to 64 KiB.

    Raises:
        ValueError: If the configured setting is not a positive integer.
    """
    value = getattr(settings, "MAX_PUZZLE_PAYLOAD_BYTES", MAX_PUZZLE_PAYLOAD_BYTES)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"Setting MAX_PUZZLE_PAYLOAD_BYTES must be a positive integer, got {value!r}."
        raise ValueError(msg)
    return value


def _is_partial_request(request: HttpRequest) -> bool:
    """Return whether ``request`` expects an HTML partial fragment response.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        ``True`` when ``X-Partial-Request`` is ``"true"`` (case-insensitive).
    """
    return request.headers.get("X-Partial-Request", "").strip().lower() == "true"


def _build_guard_error_response(
    request: HttpRequest,
    *,
    status: int,
    error_code: str,
    detail: str,
    details: list[str] | None = None,
) -> HttpResponse:
    """Build a JSON or CSP-safe HTML partial error response for guard rejections.

    Args:
        request: Incoming Django HTTP request.
        status: HTTP status code (for example ``400`` or ``413``).
        error_code: Stable machine-readable error identifier.
        detail: Human-readable summary message.
        details: Optional list of granular validation error strings.

    Returns:
        An :class:`HttpResponse` containing a CSP-safe HTML alert fragment for
        partial requests, or a :class:`JsonResponse` otherwise.
    """
    if _is_partial_request(request):
        items_html = ""
        if details:
            escaped_items = "".join(f"<li>{escape(item)}</li>" for item in details)
            items_html = (
                '<ul class="mt-2 list-disc space-y-1 pl-5 text-sm '
                'text-rose-800 dark:text-rose-200">'
                f"{escaped_items}</ul>"
            )
        html = (
            '<div role="alert" data-puzzle-error-banner '
            f'data-error-code="{escape(error_code)}" '
            'class="rounded-xl border border-rose-200 bg-rose-50 p-4 text-rose-900 '
            'shadow-xs dark:border-rose-800/80 dark:bg-rose-950/60 dark:text-rose-100">'
            f'<p class="text-sm font-semibold">{escape(detail)}</p>'
            f"{items_html}"
            "</div>"
        )
        return HttpResponse(html, status=status, content_type="text/html; charset=utf-8")

    payload: dict[str, object] = {
        "error": error_code,
        "detail": detail,
    }
    if details is not None:
        payload["details"] = details
    return JsonResponse(payload, status=status)


def parse_and_validate_puzzle_request(
    request: HttpRequest,
) -> tuple[ParsedPuzzlePayload | None, HttpResponse | None]:
    """Enforce payload size limits, JSON structure, and Sudoku puzzle invariants.

    Validates the request body and constructs/validates the :class:`SudokuPuzzle`
    before any request can reach the solver engine or background task queue.

    Args:
        request: Incoming Django HTTP request carrying a JSON puzzle payload.

    Returns:
        A ``(parsed_payload, error_response)`` pair. Exactly one element is
        non-``None``: ``(ParsedPuzzlePayload, None)`` on success, or
        ``(None, HttpResponse)`` with HTTP 400 or 413 on failure.
    """
    max_bytes = _get_max_payload_bytes()

    content_length_header = request.META.get("CONTENT_LENGTH")
    if content_length_header not in (None, ""):
        try:
            declared_length = int(content_length_header)
        except ValueError, TypeError:
            logger.warning(
                "Rejected puzzle request with invalid Content-Length header",
                extra={"event": "puzzle_payload_invalid_content_length"},
            )
            return None, _build_guard_error_response(
                request,
                status=400,
                error_code="invalid_content_length",
                detail="Invalid Content-Length header.",
            )
        if declared_length < 0:
            logger.warning(
                "Rejected puzzle request with negative Content-Length header",
                extra={
                    "event": "puzzle_payload_invalid_content_length",
                    "content_length": declared_length,
                },
            )
            return None, _build_guard_error_response(
                request,
                status=400,
                error_code="invalid_content_length",
                detail="Invalid Content-Length header.",
            )
        if declared_length > max_bytes:
            logger.warning(
                "Rejected oversized puzzle request via Content-Length header",
                extra={
                    "event": "puzzle_payload_too_large",
                    "content_length": declared_length,
                    "max_bytes": max_bytes,
                },
            )
            return None, _build_guard_error_response(
                request,
                status=413,
                error_code="payload_too_large",
                detail=f"Request payload exceeds the maximum size of {max_bytes} bytes.",
            )

    body = request.body
    if len(body) > max_bytes:
        logger.warning(
            "Rejected oversized puzzle request body",
            extra={
                "event": "puzzle_payload_too_large",
                "body_bytes": len(body),
                "max_bytes": max_bytes,
            },
        )
        return None, _build_guard_error_response(
            request,
            status=413,
            error_code="payload_too_large",
            detail=f"Request payload exceeds the maximum size of {max_bytes} bytes.",
        )

    if not body:
        logger.info(
            "Rejected empty puzzle request body",
            extra={"event": "puzzle_payload_empty"},
        )
        return None, _build_guard_error_response(
            request,
            status=400,
            error_code="empty_payload",
            detail="Request body must contain a JSON puzzle object.",
        )

    try:
        decoded = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        logger.warning(
            "Rejected malformed puzzle JSON payload",
            extra={"event": "puzzle_payload_invalid_json"},
        )
        return None, _build_guard_error_response(
            request,
            status=400,
            error_code="invalid_json",
            detail="Request body must be valid UTF-8 JSON.",
        )

    if not isinstance(decoded, dict):
        logger.warning(
            "Rejected non-object puzzle JSON payload",
            extra={
                "event": "puzzle_payload_not_object",
                "payload_type": type(decoded).__name__,
            },
        )
        return None, _build_guard_error_response(
            request,
            status=400,
            error_code="invalid_payload",
            detail="Request body must be a JSON object.",
        )

    raw_data: dict[str, object] = {str(key): value for key, value in decoded.items()}
    try:
        puzzle = SudokuPuzzle.from_dict(raw_data)
        assert_valid_puzzle(puzzle)
    except PuzzleValidationError as exc:
        logger.warning(
            "Rejected invalid Sudoku puzzle payload",
            extra={
                "event": "puzzle_validation_failed",
                "error_count": len(exc.errors),
            },
        )
        return None, _build_guard_error_response(
            request,
            status=400,
            error_code="invalid_puzzle",
            detail="Puzzle payload failed validation.",
            details=list(exc.errors),
        )

    return ParsedPuzzlePayload(puzzle=puzzle, raw_data=raw_data), None
