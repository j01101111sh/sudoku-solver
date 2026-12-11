"""Unit tests for the CSP-safe Vite asset Django template tag."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from django.test import override_settings

from config.templatetags.vite_tags import clear_manifest_cache, load_vite_manifest, vite_asset


def test_vite_asset_prod_renders_css_and_module_script_with_nonce(
    sample_vite_manifest: Path,
) -> None:
    """Verify production mode resolves imported CSS, entry CSS, JS, and CSP nonce."""
    clear_manifest_cache()
    with override_settings(
        DEBUG=False,
        VITE_DEV_MODE=False,
        VITE_MANIFEST_PATH=sample_vite_manifest,
    ):
        rendered = vite_asset({"csp_nonce": "nonce-prod-42"}, "src/main.ts")

    expected_shared_css = (
        '<link rel="stylesheet" href="/static/assets/shared-abc123.css" nonce="nonce-prod-42">'
    )
    expected_main_css = (
        '<link rel="stylesheet" href="/static/assets/main-def456.css" nonce="nonce-prod-42">'
    )
    expected_main_js = (
        '<script type="module" src="/static/assets/main-def456.js" nonce="nonce-prod-42"></script>'
    )
    assert expected_shared_css in rendered
    assert expected_main_css in rendered
    assert expected_main_js in rendered
    clear_manifest_cache()


def test_vite_asset_dev_mode_renders_vite_client_and_entry() -> None:
    """Verify VITE_DEV_MODE emits Vite client and entry module tags with optional nonce."""
    with override_settings(
        VITE_DEV_MODE=True,
        VITE_DEV_SERVER_URL="http://localhost:5173/",
    ):
        with_nonce = vite_asset({"csp_nonce": "nonce-dev-7"}, "src/main.ts")
        without_nonce = vite_asset({}, "/src/main.ts")

    expected_client_nonced = (
        '<script type="module" src="http://localhost:5173/@vite/client" '
        'nonce="nonce-dev-7"></script>'
    )
    expected_entry_nonced = (
        '<script type="module" src="http://localhost:5173/src/main.ts" '
        'nonce="nonce-dev-7"></script>'
    )
    expected_client_plain = (
        '<script type="module" src="http://localhost:5173/@vite/client"></script>'
    )
    expected_entry_plain = '<script type="module" src="http://localhost:5173/src/main.ts"></script>'

    assert expected_client_nonced in with_nonce
    assert expected_entry_nonced in with_nonce
    assert expected_client_plain in without_nonce
    assert expected_entry_plain in without_nonce


def test_vite_asset_missing_manifest_logs_warning_and_returns_empty(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify missing Vite manifest degrades gracefully with a structured warning."""
    clear_manifest_cache()
    missing_path = tmp_path / "does-not-exist" / "manifest.json"
    with (
        override_settings(DEBUG=False, VITE_DEV_MODE=False, VITE_MANIFEST_PATH=missing_path),
        caplog.at_level(logging.WARNING, logger="config.templatetags.vite_tags"),
    ):
        rendered = vite_asset({}, "src/main.ts")

    assert rendered == ""
    assert any("Unable to load Vite manifest" in rec.message for rec in caplog.records)
    clear_manifest_cache()


def test_vite_asset_invalid_manifest_and_missing_entry(
    tmp_path: Path,
    sample_vite_manifest: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify malformed JSON, non-object JSON, and unknown entries fail safely."""
    clear_manifest_cache()
    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text("{bad json", encoding="utf-8")

    array_path = tmp_path / "array.json"
    array_path.write_text("[]", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="config.templatetags.vite_tags"):
        with override_settings(DEBUG=True, VITE_DEV_MODE=False, VITE_MANIFEST_PATH=corrupt_path):
            assert vite_asset({}, "src/main.ts") == ""
        with override_settings(DEBUG=True, VITE_DEV_MODE=False, VITE_MANIFEST_PATH=array_path):
            assert vite_asset({}, "src/main.ts") == ""
        with override_settings(
            DEBUG=True,
            VITE_DEV_MODE=False,
            VITE_MANIFEST_PATH=sample_vite_manifest,
        ):
            assert vite_asset({}, "src/unknown.ts") == ""

    assert len(caplog.records) >= 3
    clear_manifest_cache()


def test_vite_manifest_caching_vs_debug_reload(sample_vite_manifest: Path) -> None:
    """Verify manifest reads are cached in production and reloaded live in DEBUG mode."""
    clear_manifest_cache()
    with override_settings(DEBUG=False, VITE_MANIFEST_PATH=sample_vite_manifest):
        initial = load_vite_manifest()
        assert initial["src/main.ts"]["file"] == "assets/main-def456.js"

        updated_data = {"src/main.ts": {"file": "assets/main-updated.js"}}
        sample_vite_manifest.write_text(json.dumps(updated_data), encoding="utf-8")

        cached = load_vite_manifest()
        assert cached["src/main.ts"]["file"] == "assets/main-def456.js"

        clear_manifest_cache()
        reloaded_prod = load_vite_manifest()
        assert reloaded_prod["src/main.ts"]["file"] == "assets/main-updated.js"

    with override_settings(DEBUG=True, VITE_MANIFEST_PATH=sample_vite_manifest):
        live_data = {"src/main.ts": {"file": "assets/main-live.js"}}
        sample_vite_manifest.write_text(json.dumps(live_data), encoding="utf-8")
        reloaded_debug = load_vite_manifest()
        assert reloaded_debug["src/main.ts"]["file"] == "assets/main-live.js"

    clear_manifest_cache()


def test_vite_asset_evaluates_lazy_nonce_object(sample_vite_manifest: Path) -> None:
    """Verify vite_asset forces string evaluation of Django 6.0 LazyNonce objects."""
    from django.utils.csp import LazyNonce

    clear_manifest_cache()
    lazy_nonce = LazyNonce()
    assert bool(lazy_nonce) is False

    with override_settings(
        DEBUG=False,
        VITE_DEV_MODE=False,
        VITE_MANIFEST_PATH=sample_vite_manifest,
    ):
        rendered = vite_asset({"csp_nonce": lazy_nonce}, "src/main.ts")

    assert bool(lazy_nonce) is True
    assert f'nonce="{lazy_nonce}"' in rendered
    clear_manifest_cache()
