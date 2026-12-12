"""HTTP request correlation ID and structured completion logging middleware."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from django.http import HttpRequest
from django.http.response import HttpResponseBase

from config.logging_utils import (
    generate_correlation_id,
    reset_correlation_id,
    sanitize_correlation_id,
    sanitize_log_value,
    set_correlation_id,
)

__all__ = ["RequestCorrelationMiddleware"]

logger = logging.getLogger(__name__)


class RequestCorrelationMiddleware:
    """Bind a sanitized ``X-Request-ID`` correlation ID for each HTTP request.

    Reads an incoming ``X-Request-ID`` header (alphanumeric, ``-``, and ``_``,
    up to 64 characters) or generates a cryptographically random hex ID via
    :func:`config.logging_utils.generate_correlation_id`. Binds the identifier
    via ``contextvars`` for the request lifecycle, echoes ``X-Request-ID`` on
    the response, emits a structured ``http_request_completed`` log record, and
    resets the context variable in a ``finally`` block.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        """Store the next middleware or view callable in the Django chain.

        Args:
            get_response: Next callable accepting an :class:`HttpRequest` and
                returning an :class:`HttpResponseBase`.
        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        """Process an incoming request within a bound correlation ID context.

        Args:
            request: Incoming Django HTTP request.

        Returns:
            HTTP response with the ``X-Request-ID`` header attached.
        """
        incoming_header = request.headers.get("X-Request-ID")
        correlation_id = sanitize_correlation_id(incoming_header) or generate_correlation_id()
        token = set_correlation_id(correlation_id)
        started = time.perf_counter()
        response: HttpResponseBase | None = None

        try:
            response = self.get_response(request)
            response["X-Request-ID"] = correlation_id
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            status_code = response.status_code if response is not None else 500
            logger.info(
                "HTTP request completed",
                extra={
                    "event": "http_request_completed",
                    "method": sanitize_log_value(request.method or "UNKNOWN", max_length=16),
                    "path": sanitize_log_value(request.path, max_length=256),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            reset_correlation_id(token)
