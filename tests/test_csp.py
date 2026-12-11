"""Unit tests for Django 6.0 native CSP headers, nonce rotation, and violation logging."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import pytest
from django.test import Client, override_settings

from config.settings.base import build_csp_policy
from config.views import MAX_CSP_REPORT_BYTES

_NONCE_RE = re.compile(r"'nonce-([^']+)'")


def test_home_response_includes_strict_csp_header(client: Client) -> None:
    """Verify HTML responses carry a strict enforcing Content-Security-Policy header."""
    response = client.get("/")
    assert response.status_code == 200

    csp_header = response.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp_header
    assert "object-src 'none'" in csp_header
    assert "frame-ancestors 'none'" in csp_header
    assert "base-uri 'self'" in csp_header
    assert "form-action 'self'" in csp_header
    assert "'unsafe-inline'" not in csp_header
    assert "'unsafe-eval'" not in csp_header


def test_csp_nonce_is_present_and_rotates_across_requests(client: Client) -> None:
    """Verify csp_nonce is exposed in template context and rotates per request."""
    first = client.get("/")
    second = client.get("/")

    first_header = first.headers["Content-Security-Policy"]
    second_header = second.headers["Content-Security-Policy"]

    first_match = _NONCE_RE.search(first_header)
    second_match = _NONCE_RE.search(second_header)
    assert first_match is not None
    assert second_match is not None

    first_nonce = first_match.group(1)
    second_nonce = second_match.group(1)
    assert first_nonce != second_nonce
    assert str(first.context["csp_nonce"]) == first_nonce
    assert str(second.context["csp_nonce"]) == second_nonce


def test_csp_report_only_header_when_configured(client: Client) -> None:
    """Verify SECURE_CSP_REPORT_ONLY emits the report-only header without enforcing."""
    report_only_policy = build_csp_policy(report_uri="/csp-report/")
    with override_settings(SECURE_CSP={}, SECURE_CSP_REPORT_ONLY=report_only_policy):
        response = client.get("/")

    assert response.status_code == 200
    assert "Content-Security-Policy" not in response.headers
    report_only_header = response.headers.get("Content-Security-Policy-Report-Only", "")
    assert "default-src 'self'" in report_only_header
    assert "report-uri /csp-report/" in report_only_header


def test_csp_report_endpoint_accepts_valid_payload_and_logs(
    client: Client,
    csp_violation_payload: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify POST /csp-report/ logs valid violation payloads and returns HTTP 204."""
    with caplog.at_level(logging.WARNING, logger="config.security"):
        response = client.post(
            "/csp-report/",
            data=json.dumps(csp_violation_payload),
            content_type="application/csp-report",
        )

    assert response.status_code == 204
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.message == "CSP violation reported"
    report = getattr(record, "csp_report", {})
    assert report["effective-directive"] == "script-src"
    assert report["blocked-uri"] == "https://evil.example/inject.js"


def test_csp_report_endpoint_accepts_reporting_api_list(
    client: Client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify POST /csp-report/ accepts Reporting API v1 array payloads."""
    payload = [
        {
            "type": "csp-violation",
            "body": {
                "documentURL": "https://sudoku.example/",
                "effectiveDirective": "style-src",
                "blockedURL": "inline",
                "disposition": "enforce",
            },
        },
    ]
    with caplog.at_level(logging.WARNING, logger="config.security"):
        response = client.post(
            "/csp-report/",
            data=json.dumps(payload),
            content_type="application/reports+json",
        )

    assert response.status_code == 204
    assert len(caplog.records) == 1
    report = getattr(caplog.records[0], "csp_report", {})
    assert report["effectiveDirective"] == "style-src"
    assert report["blockedURL"] == "inline"


def test_csp_report_endpoint_sanitizes_log_injection(
    client: Client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify control characters in CSP reports are stripped before logging."""
    payload = {
        "csp-report": {
            "blocked-uri": "https://evil.example/\r\nFAKE_LOG_ENTRY",
            "violated-directive": "script-src\n'self'",
        },
    }
    with caplog.at_level(logging.WARNING, logger="config.security"):
        response = client.post(
            "/csp-report/",
            data=json.dumps(payload),
            content_type="application/json",
        )

    assert response.status_code == 204
    report = getattr(caplog.records[0], "csp_report", {})
    assert "\n" not in report["blocked-uri"]
    assert "\r" not in report["blocked-uri"]
    assert "\n" not in report["violated-directive"]


def test_csp_report_endpoint_rejects_invalid_and_oversized_payloads(client: Client) -> None:
    """Verify malformed, empty, non-object, oversized, and GET requests are rejected."""
    assert client.get("/csp-report/").status_code == 405

    assert client.post("/csp-report/", data="", content_type="application/json").status_code == 400

    assert (
        client.post(
            "/csp-report/",
            data="{not-valid-json",
            content_type="application/json",
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/csp-report/",
            data=json.dumps("plain-string"),
            content_type="application/json",
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/csp-report/",
            data=json.dumps(["not-a-dict"]),
            content_type="application/json",
        ).status_code
        == 400
    )

    oversized_body = json.dumps({"csp-report": {"blocked-uri": "x" * (MAX_CSP_REPORT_BYTES + 1)}})
    assert (
        client.post(
            "/csp-report/",
            data=oversized_body,
            content_type="application/json",
        ).status_code
        == 413
    )
