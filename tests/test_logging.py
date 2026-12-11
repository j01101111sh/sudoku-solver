"""Unit tests for structured JSON log formatting and log sanitization helpers."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from config.logging_utils import JsonLogFormatter, sanitize_log_value


def test_json_log_formatter_emits_structured_fields() -> None:
    """Verify JsonLogFormatter serializes core and extra attributes as valid JSON."""
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="puzzles.tasks",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Processed puzzle %s",
        args=("abc123",),
        exc_info=None,
    )
    record.event = "puzzle_solved"
    record.elapsed_ms = 12.5
    record.custom_path = Path("/var/log/sudoku.log")

    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "puzzles.tasks"
    assert parsed["message"] == "Processed puzzle abc123"
    assert parsed["event"] == "puzzle_solved"
    assert parsed["elapsed_ms"] == 12.5
    assert parsed["custom_path"] == "/var/log/sudoku.log"
    assert parsed["timestamp"].endswith("+00:00")


def test_json_log_formatter_includes_exception_traceback() -> None:
    """Verify JsonLogFormatter captures exception info cleanly when present."""
    formatter = JsonLogFormatter()
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="config.views",
        level=logging.ERROR,
        pathname=__file__,
        lineno=42,
        msg="Operation failed",
        args=(),
        exc_info=exc_info,
    )
    record.stack_info = "Stack trace line"

    parsed = json.loads(formatter.format(record))
    assert "RuntimeError: boom" in parsed["exception"]
    assert parsed["stack_info"] == "Stack trace line"


def test_sanitize_log_value_strips_control_chars_and_truncates() -> None:
    """Verify sanitize_log_value prevents newline log injection and caps length."""
    dirty = "https://example.com/\r\nINJECTED\tLINE\x00END"
    cleaned = sanitize_log_value(dirty)
    assert "\n" not in cleaned
    assert "\r" not in cleaned
    assert "\x00" not in cleaned
    assert cleaned == "https://example.com/ INJECTED LINE END"

    truncated = sanitize_log_value("a" * 40, max_length=10)
    assert truncated == "aaaaaaaaaa..."
