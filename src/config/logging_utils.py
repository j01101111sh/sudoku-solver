"""Structured JSON logging utilities and log-injection sanitization helpers."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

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
