"""Operational health, readiness, and CSP violation reporting views."""

from __future__ import annotations

import json
import logging
import secrets
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from config.logging_utils import sanitize_log_value

logger = logging.getLogger(__name__)
security_logger = logging.getLogger("config.security")

MAX_CSP_REPORT_BYTES = 16 * 1024

_CSP_REPORT_FIELDS: tuple[str, ...] = (
    "document-uri",
    "documentURL",
    "referrer",
    "violated-directive",
    "effective-directive",
    "effectiveDirective",
    "blocked-uri",
    "blockedURL",
    "source-file",
    "sourceFile",
    "line-number",
    "lineNumber",
    "column-number",
    "columnNumber",
    "disposition",
    "status-code",
    "statusCode",
)


def _check_database() -> bool:
    """Verify PostgreSQL/database connectivity via a lightweight probe query.

    Returns:
        ``True`` if the database responds cleanly, otherwise ``False``.
    """
    try:
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        logger.exception("Readiness probe failed for database", extra={"event": "readyz_db_error"})
        return False
    return True


def _check_cache() -> bool:
    """Verify Redis/cache connectivity via an ephemeral cryptographic probe key.

    Returns:
        ``True`` if a cache write/read round-trip succeeds, otherwise ``False``.
    """
    probe_key = f"readyz:{secrets.token_hex(8)}"
    probe_value = secrets.token_hex(8)
    try:
        cache.set(probe_key, probe_value, timeout=10)
        observed = cache.get(probe_key)
        cache.delete(probe_key)
    except Exception:
        logger.exception("Readiness probe failed for cache", extra={"event": "readyz_cache_error"})
        return False

    if observed != probe_value:
        logger.error(
            "Readiness cache probe returned mismatched value",
            extra={"event": "readyz_cache_mismatch"},
        )
        return False
    return True


def _sanitize_report_dict(raw_report: dict[str, Any]) -> dict[str, str]:
    """Extract and sanitize allowed CSP violation fields from a report dict.

    Args:
        raw_report: Raw decoded JSON dictionary representing a single violation.

    Returns:
        A flat dictionary of sanitized strings safe to emit in structured logs.
    """
    summary: dict[str, str] = {}
    for field in _CSP_REPORT_FIELDS:
        if field in raw_report and raw_report[field] is not None:
            summary[field] = sanitize_log_value(raw_report[field])
    return summary


def _extract_csp_reports(payload: Any) -> list[dict[str, str]] | None:
    """Normalize legacy CSP and Reporting API JSON payloads into sanitized dicts.

    Args:
        payload: Decoded JSON body submitted to the CSP reporting endpoint.

    Returns:
        A non-empty list of sanitized report dicts, or ``None`` if the payload
        structure is invalid.
    """
    if isinstance(payload, dict):
        nested = payload.get("csp-report")
        if isinstance(nested, dict):
            return [_sanitize_report_dict(nested)]
        body = payload.get("body")
        if isinstance(body, dict):
            return [_sanitize_report_dict(body)]
        return [_sanitize_report_dict(payload)]

    if isinstance(payload, list) and payload:
        reports: list[dict[str, str]] = []
        for item in payload:
            if not isinstance(item, dict):
                return None
            body = item.get("body")
            target = body if isinstance(body, dict) else item
            reports.append(_sanitize_report_dict(target))
        return reports

    return None


@require_GET
def healthz(request: HttpRequest) -> JsonResponse:
    """Return a lightweight liveness probe response.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        HTTP 200 JSON response confirming the Django process is alive.
    """
    _ = request
    return JsonResponse({"status": "ok"}, status=200)


@require_GET
def readyz(request: HttpRequest) -> JsonResponse:
    """Verify database and cache dependencies and return readiness status.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        HTTP 200 JSON response when all dependencies are reachable, or HTTP 503
        with per-component status when any check fails.
    """
    _ = request
    db_ok = _check_database()
    cache_ok = _check_cache()
    checks = {
        "database": "ok" if db_ok else "error",
        "cache": "ok" if cache_ok else "error",
    }
    if db_ok and cache_ok:
        return JsonResponse({"status": "ok", "checks": checks}, status=200)
    return JsonResponse({"status": "unavailable", "checks": checks}, status=503)


@csrf_exempt
@require_POST
def csp_report(request: HttpRequest) -> HttpResponse:
    """Ingest and log browser Content Security Policy violation reports safely.

    Validates payload size (maximum 16 KiB) and JSON structure, sanitizes all
    report fields to prevent log injection, and logs structured warnings to the
    ``config.security`` logger.

    Args:
        request: Incoming HTTP POST request carrying a JSON CSP report.

    Returns:
        HTTP 204 on accepted report, HTTP 400 on malformed JSON, or HTTP 413
        when the payload exceeds ``MAX_CSP_REPORT_BYTES``.
    """
    content_length_header = request.META.get("CONTENT_LENGTH")
    if content_length_header:
        try:
            declared_length = int(content_length_header)
        except ValueError:
            return HttpResponse(status=400)
        if declared_length > MAX_CSP_REPORT_BYTES:
            security_logger.warning(
                "Rejected oversized CSP report via Content-Length header",
                extra={"event": "csp_report_too_large", "content_length": declared_length},
            )
            return HttpResponse(status=413)

    body = request.body
    if len(body) > MAX_CSP_REPORT_BYTES:
        security_logger.warning(
            "Rejected oversized CSP report payload",
            extra={"event": "csp_report_too_large", "body_bytes": len(body)},
        )
        return HttpResponse(status=413)

    if not body:
        return HttpResponse(status=400)

    try:
        decoded = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        security_logger.warning(
            "Rejected malformed CSP report JSON",
            extra={"event": "csp_report_invalid_json"},
        )
        return HttpResponse(status=400)

    reports = _extract_csp_reports(decoded)
    if reports is None:
        return HttpResponse(status=400)

    for report in reports:
        security_logger.warning(
            "CSP violation reported",
            extra={"event": "csp_violation", "csp_report": report},
        )

    return HttpResponse(status=204)
