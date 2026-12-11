"""Unit tests for Django 6.0 native Template Partials and CSP-safe HTML markup."""

from __future__ import annotations

import re

from django.test import Client

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b", re.IGNORECASE)
_INLINE_STYLE_ATTR_RE = re.compile(r"\sstyle\s*=", re.IGNORECASE)
_INLINE_EVENT_ATTR_RE = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)


def test_home_full_page_renders_layout_and_partials(client: Client) -> None:
    """Verify GET / renders the full HTML page including inline and reusable partials."""
    response = client.get("/")
    assert response.status_code == 200
    html = response.content.decode("utf-8")

    assert "<!DOCTYPE html>" in html
    assert "data-theme-toggle" in html
    assert 'data-partial-url="/"' in html
    assert 'data-partial-target="#status-card-container"' in html
    assert "data-status-card" in html
    assert "Django 6.0 Template Partials" in html
    assert "ImmediateBackend" in html


def test_home_html_is_strictly_csp_safe(client: Client) -> None:
    """Verify rendered HTML contains zero inline scripts, styles, or DOM event handlers."""
    response = client.get("/")
    html = response.content.decode("utf-8")

    for match in _SCRIPT_TAG_RE.finditer(html):
        assert "src=" in match.group(1)

    assert _STYLE_TAG_RE.search(html) is None
    assert _INLINE_STYLE_ATTR_RE.search(html) is None
    assert _INLINE_EVENT_ATTR_RE.search(html) is None


def test_home_partial_request_renders_only_status_card(client: Client) -> None:
    """Verify X-Partial-Request: true returns only the status_card partial fragment."""
    response = client.get("/", headers={"X-Partial-Request": "true"})
    assert response.status_code == 200
    fragment = response.content.decode("utf-8")

    assert "data-status-card" in fragment
    assert "ImmediateBackend" in fragment
    assert "default, solver, generator" in fragment
    assert "<!DOCTYPE html>" not in fragment
    assert "<html" not in fragment
    assert "<header" not in fragment


def test_home_partial_request_rotates_request_token(client: Client) -> None:
    """Verify consecutive partial refreshes generate distinct cryptographic tokens."""
    first = client.get("/", headers={"X-Partial-Request": "true"}).content.decode("utf-8")
    second = client.get("/", headers={"X-Partial-Request": "true"}).content.decode("utf-8")
    assert first != second
