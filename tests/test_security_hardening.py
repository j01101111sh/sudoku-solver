"""Security hardening, strict CSP enforcement, CSRF, and static audit regression tests."""

from __future__ import annotations

import ast
import importlib
import io
import json
import re
import secrets
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Final

import pytest
from django.core import checks
from django.core.management import call_command
from django.test import Client, override_settings

_PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
_SRC_ROOT: Final[Path] = _PROJECT_ROOT / "src"

_CSP_NONCE_RE: Final[re.Pattern[str]] = re.compile(r"'nonce-([^']+)'")
_EVENT_HANDLER_ATTR_RE: Final[re.Pattern[str]] = re.compile(r"^on[a-z]+$", re.IGNORECASE)

_DETERMINISTIC_PRNG_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "sudoku_engine/generator.py",
    }
)
_DISALLOWED_MODULE_RANDOM_CALLS: Final[frozenset[str]] = frozenset(
    {
        "choice",
        "choices",
        "getrandbits",
        "randbytes",
        "randint",
        "random",
        "randrange",
        "sample",
        "shuffle",
    }
)
_HARDCODED_SECRET_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("PEM private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("Django insecure key literal", re.compile(r"django-insecure-")),
    ("GitHub personal access token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("API secret key literal", re.compile(r"\bsk-(?:live|test|proj)?-?[A-Za-z0-9]{24,}\b")),
)

_PRIMARY_HTML_ROUTES: Final[tuple[str, ...]] = (
    "/",
    "/solver/",
    "/play/",
    "/tools/killer-combinations/",
    "/daily/",
    "/account/login/",
    "/account/register/",
    "/api/v1/docs/",
)

_PARTIAL_HTML_ROUTES: Final[tuple[str, ...]] = (
    "/tools/killer-combinations/?size=2&sum=3",
    "/daily/",
)


class _StrictHtmlAuditParser(HTMLParser):
    """HTML parser that flags inline scripts without matching nonces, styles, and handlers."""

    def __init__(self, expected_nonce: str | None) -> None:
        """Initialize the HTML security audit parser.

        Args:
            expected_nonce: Per-request CSP nonce extracted from the response
                ``Content-Security-Policy`` header, if present.
        """
        super().__init__(convert_charrefs=True)
        self.expected_nonce = expected_nonce
        self.unnonced_scripts: list[dict[str, str | None]] = []
        self.inline_style_tags: list[tuple[str, str | None]] = []
        self.event_handler_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Inspect each HTML start tag for CSP-incompatible inline constructs.

        Args:
            tag: Lowercase HTML tag name.
            attrs: Sequence of ``(attribute_name, attribute_value)`` pairs.
        """
        tag_lower = tag.lower()
        attr_map: dict[str, str | None] = {name.lower(): value for name, value in attrs}

        if tag_lower == "script":
            script_type = (attr_map.get("type") or "").strip().lower()
            if script_type != "application/json":
                script_nonce = attr_map.get("nonce")
                if not script_nonce or (
                    self.expected_nonce is not None and script_nonce != self.expected_nonce
                ):
                    self.unnonced_scripts.append(attr_map)

        for attr_name, attr_value in attrs:
            lowered_name = attr_name.lower()
            if lowered_name == "style":
                self.inline_style_tags.append((tag_lower, attr_value))
            elif _EVENT_HANDLER_ATTR_RE.match(lowered_name):
                self.event_handler_attrs.append((tag_lower, lowered_name))


def _extract_csp_nonce(csp_header: str) -> str | None:
    """Extract the first ``'nonce-...'`` token from a CSP header value.

    Args:
        csp_header: Raw ``Content-Security-Policy`` HTTP response header.

    Returns:
        The extracted nonce string, or ``None`` if no nonce directive is present.
    """
    match = _CSP_NONCE_RE.search(csp_header)
    return match.group(1) if match else None


# Django runs model field checks against every configured database. On SQLite,
# JSONField support is detected by opening a cursor, so the test needs DB access.
@pytest.mark.django_db
def test_django_deploy_check_passes_with_zero_warnings_under_prod_settings() -> None:
    """Verify Django deploy system checks emit zero warnings under production hardening."""
    strong_secret_key = secrets.token_urlsafe(50)
    with override_settings(
        DEBUG=False,
        SECRET_KEY=strong_secret_key,
        ALLOWED_HOSTS=["example.com"],
        SECURE_SSL_REDIRECT=True,
        SECURE_REDIRECT_EXEMPT=[r"^healthz/$", r"^readyz/$"],
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        CSRF_COOKIE_SECURE=True,
        CSRF_COOKIE_SAMESITE="Lax",
        SECURE_HSTS_SECONDS=31536000,
        SECURE_HSTS_INCLUDE_SUBDOMAINS=True,
        SECURE_HSTS_PRELOAD=True,
        SECURE_CONTENT_TYPE_NOSNIFF=True,
        SECURE_REFERRER_POLICY="strict-origin-when-cross-origin",
        SECURE_CROSS_ORIGIN_OPENER_POLICY="same-origin",
        X_FRAME_OPTIONS="DENY",
        # The test runner swaps every mailer for locmem, which the deploy check
        # (mail.E001) rejects, so restore the production SMTP mailer here.
        MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}},
    ):
        issues = checks.run_checks(include_deployment_checks=True)
        warnings_or_higher = [msg for msg in issues if msg.level >= checks.WARNING]
        assert warnings_or_higher == [], (
            f"Unexpected Django deploy warnings: {[str(m) for m in warnings_or_higher]}"
        )

        stdout = io.StringIO()
        stderr = io.StringIO()
        call_command(
            "check",
            deploy=True,
            fail_level="WARNING",
            stdout=stdout,
            stderr=stderr,
        )


def test_prod_settings_module_exposes_all_hardened_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify config.settings.prod configures all required production security defaults."""
    monkeypatch.setenv("DJANGO_SECRET_KEY", secrets.token_urlsafe(50))
    monkeypatch.setenv("ALLOWED_HOSTS", "example.com")
    monkeypatch.delenv("CSP_REPORT_ONLY", raising=False)
    sys.modules.pop("config.settings.prod", None)

    try:
        prod_mod = importlib.import_module("config.settings.prod")
        assert prod_mod.DEBUG is False
        assert prod_mod.VITE_DEV_MODE is False
        assert prod_mod.ALLOWED_HOSTS == ["example.com"]
        assert prod_mod.SECURE_SSL_REDIRECT is True
        assert prod_mod.SESSION_COOKIE_SECURE is True
        assert prod_mod.SESSION_COOKIE_HTTPONLY is True
        assert prod_mod.CSRF_COOKIE_SECURE is True
        assert prod_mod.SECURE_HSTS_SECONDS >= 31536000
        assert prod_mod.SECURE_HSTS_INCLUDE_SUBDOMAINS is True
        assert prod_mod.SECURE_HSTS_PRELOAD is True
        assert prod_mod.SECURE_CONTENT_TYPE_NOSNIFF is True
        assert prod_mod.SECURE_REFERRER_POLICY == "strict-origin-when-cross-origin"
        assert prod_mod.SECURE_CROSS_ORIGIN_OPENER_POLICY == "same-origin"
        assert prod_mod.X_FRAME_OPTIONS == "DENY"
        assert prod_mod.SECURE_CSP
        serialized_csp = str(prod_mod.SECURE_CSP).lower()
        assert "unsafe-inline" not in serialized_csp
        assert "unsafe-eval" not in serialized_csp
    finally:
        sys.modules.pop("config.settings.prod", None)


@pytest.mark.django_db
@pytest.mark.parametrize("route", _PRIMARY_HTML_ROUTES)
def test_primary_pages_enforce_strict_csp_and_security_headers(
    client: Client,
    route: str,
) -> None:
    """Verify primary HTML pages emit strict CSP, security headers, and zero inline code."""
    response = client.get(route)
    assert response.status_code == 200, f"Expected 200 for {route}, got {response.status_code}"

    csp_header = response.headers.get("Content-Security-Policy", "")
    assert csp_header, f"Missing Content-Security-Policy header on {route}"
    assert "unsafe-inline" not in csp_header.lower()
    assert "unsafe-eval" not in csp_header.lower()

    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"
    assert response.headers.get("Referrer-Policy"), f"Missing Referrer-Policy on {route}"

    parser = _StrictHtmlAuditParser(expected_nonce=_extract_csp_nonce(csp_header))
    parser.feed(response.content.decode("utf-8"))

    assert parser.unnonced_scripts == [], (
        f"Executable <script> without matching CSP nonce on {route}: {parser.unnonced_scripts}"
    )
    assert parser.inline_style_tags == [], (
        f"Inline style= attribute found on {route}: {parser.inline_style_tags}"
    )
    assert parser.event_handler_attrs == [], (
        f"Inline on*= event handler found on {route}: {parser.event_handler_attrs}"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("route", _PARTIAL_HTML_ROUTES)
def test_partial_fragments_enforce_strict_csp_and_zero_inline_code(
    client: Client,
    route: str,
) -> None:
    """Verify Django template partial responses also obey strict CSP and security headers."""
    response = client.get(route, headers={"X-Partial-Request": "true"})
    assert response.status_code == 200, f"Expected 200 for partial {route}"

    csp_header = response.headers.get("Content-Security-Policy", "")
    assert csp_header, f"Missing Content-Security-Policy header on partial {route}"
    assert "unsafe-inline" not in csp_header.lower()
    assert "unsafe-eval" not in csp_header.lower()

    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"
    assert response.headers.get("Referrer-Policy")

    parser = _StrictHtmlAuditParser(expected_nonce=_extract_csp_nonce(csp_header))
    parser.feed(response.content.decode("utf-8"))

    assert parser.unnonced_scripts == []
    assert parser.inline_style_tags == []
    assert parser.event_handler_attrs == []


@pytest.mark.django_db
def test_csrf_protection_rejects_unsafe_posts_without_token() -> None:
    """Verify CsrfViewMiddleware returns HTTP 403 on unsafe POSTs missing a CSRF token."""
    csrf_client = Client(enforce_csrf_checks=True)

    solve_response = csrf_client.post(
        "/solve/",
        data=json.dumps({"variant": "classic", "grid": "." * 81}),
        content_type="application/json",
    )
    assert solve_response.status_code == 403

    login_response = csrf_client.post(
        "/account/login/",
        data={"username": "nonexistent@example.com", "password": "not-a-real-password"},
    )
    assert login_response.status_code == 403


def test_static_audit_zero_unapproved_random_imports_in_src() -> None:
    """Verify src/ uses cryptographic secrets rather than stdlib random imports."""
    violations: list[str] = []

    for py_path in sorted(_SRC_ROOT.rglob("*.py")):
        rel_path = py_path.relative_to(_SRC_ROOT).as_posix()
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "random" and rel_path not in _DETERMINISTIC_PRNG_ALLOWLIST:
                        violations.append(f"{rel_path}:{node.lineno}: import random")
            elif isinstance(node, ast.ImportFrom) and node.module == "random":
                if rel_path not in _DETERMINISTIC_PRNG_ALLOWLIST:
                    violations.append(f"{rel_path}:{node.lineno}: from random import ...")
            elif (
                rel_path in _DETERMINISTIC_PRNG_ALLOWLIST
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "random"
                and node.func.attr in _DISALLOWED_MODULE_RANDOM_CALLS
            ):
                violations.append(
                    f"{rel_path}:{node.lineno}: module-level random.{node.func.attr}() call"
                )

    assert violations == [], f"Disallowed stdlib random usages found: {violations}"


def test_static_audit_zero_hardcoded_secrets_in_src() -> None:
    """Verify src/ contains no hardcoded cryptographic keys, tokens, or SECRET_KEY literals."""
    violations: list[str] = []

    for py_path in sorted(_SRC_ROOT.rglob("*.py")):
        rel_path = py_path.relative_to(_SRC_ROOT).as_posix()
        source = py_path.read_text(encoding="utf-8")

        for label, pattern in _HARDCODED_SECRET_PATTERNS:
            for match in pattern.finditer(source):
                line_no = source.count("\n", 0, match.start()) + 1
                violations.append(f"{rel_path}:{line_no}: matched {label}")

        tree = ast.parse(source, filename=str(py_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if (
                    "SECRET_KEY" in targets
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                    and node.value.value != ""
                ):
                    violations.append(f"{rel_path}:{node.lineno}: hardcoded SECRET_KEY literal")

    assert violations == [], f"Hardcoded secret patterns detected in src/: {violations}"
