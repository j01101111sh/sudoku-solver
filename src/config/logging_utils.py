"""Structured JSON logging utilities and log-injection sanitization helpers."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import secrets
from datetime import UTC, datetime
from typing import Any, Final

__all__ = [
    "DEFAULT_CORRELATION_ID",
    "MAX_CORRELATION_ID_LENGTH",
    "CorrelationIdFilter",
    "JsonLogFormatter",
    "generate_correlation_id",
    "get_correlation_id",
    "reset_correlation_id",
    "sanitize_correlation_id",
    "sanitize_log_value",
    "set_correlation_id",
]

DEFAULT_CORRELATION_ID: Final[str] = "-"
MAX_CORRELATION_ID_LENGTH: Final[int] = 64

_CORRELATION_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id",
    default=DEFAULT_CORRELATION_ID,
)

_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_STANDARD_LOG_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]+")


def generate_correlation_id() -> str:
    """Generate a cryptographically random 16-character hexadecimal correlation ID.

    Returns:
        A 16-character lowercase hex string produced via ``secrets.token_hex(8)``.
    """
    return secrets.token_hex(8)


def sanitize_correlation_id(value: str | None) -> str | None:
    """Validate and sanitize an incoming correlation ID header or argument.

    Accepts only non-empty strings up to 64 characters consisting exclusively of
    ASCII letters, digits, hyphens, and underscores.

    Args:
        value: Raw candidate correlation ID string or ``None``.

    Returns:
        The stripped correlation ID when valid, or ``None`` if empty, invalid,
        or longer than :data:`MAX_CORRELATION_ID_LENGTH`.
    """
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > MAX_CORRELATION_ID_LENGTH:
        return None
    if _CORRELATION_ID_RE.fullmatch(candidate) is None:
        return None
    return candidate


def get_correlation_id() -> str:
    """Return the correlation ID bound to the current execution context.

    Returns:
        The active correlation ID string, or :data:`DEFAULT_CORRELATION_ID`
        (``"-"``) when no request or task context is active.
    """
    return _CORRELATION_ID_VAR.get()


def set_correlation_id(correlation_id: str) -> contextvars.Token[str]:
    """Bind ``correlation_id`` to the current execution context.

    Args:
        correlation_id: Correlation identifier to bind for subsequent log records.

    Returns:
        A ``contextvars.Token`` that must be passed to :func:`reset_correlation_id`
        in a ``finally`` block.
    """
    return _CORRELATION_ID_VAR.set(correlation_id)


def reset_correlation_id(token: contextvars.Token[str]) -> None:
    """Restore the previous correlation ID context using ``token``.

    Args:
        token: Token returned by an earlier call to :func:`set_correlation_id`.
    """
    _CORRELATION_ID_VAR.reset(token)


class CorrelationIdFilter(logging.Filter):
    """Logging filter that attaches the active ``correlation_id`` to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Populate ``record.correlation_id`` from contextvars if not already set.

        Args:
            record: Standard Python logging record about to be emitted.

        Returns:
            Always ``True`` so the log record is passed through to handlers.
        """
        if not getattr(record, "correlation_id", None):
            record.correlation_id = get_correlation_id()
        return True


def sanitize_log_value(value: object, *, max_length: int = 512) -> str:
    """Sanitize an arbitrary untrusted value before writing it to operational logs.

    Replaces ASCII control characters (including newlines and carriage returns)
    with single spaces to prevent log injection, strips outer whitespace, and
    truncates overly long values.

    Args:
        value: Arbitrary object to coerce and sanitize as a log string.
        max_length: Maximum allowed length of the returned string.

    Returns:
        A single-line sanitized string safe for structured logging.
    """
    text = _CONTROL_CHAR_RE.sub(" ", str(value)).strip()
    if len(text) > max_length:
        return f"{text[:max_length]}..."
    return text


class JsonLogFormatter(logging.Formatter):
    """Logging formatter that emits one JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a ``LogRecord`` into a structured JSON line.

        Args:
            record: Standard Python logging record to format.

        Returns:
            A JSON-encoded string containing timestamp, level, logger, message,
            any extra structured attributes, and exception info when present.
        """
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        return json.dumps(payload, default=str, ensure_ascii=True)
