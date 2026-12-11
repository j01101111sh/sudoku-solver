"""Shared pytest fixtures for pure-Python and Django test suites."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def sample_vite_manifest(tmp_path: Path) -> Path:
    """Write a realistic Vite manifest.json fixture to a temporary directory.

    Args:
        tmp_path: Pytest-managed temporary directory path.

    Returns:
        Filesystem path to the generated ``manifest.json`` file.
    """
    manifest_data: dict[str, dict[str, Any]] = {
        "src/shared.ts": {
            "file": "assets/shared-abc123.js",
            "css": ["assets/shared-abc123.css"],
        },
        "src/main.ts": {
            "file": "assets/main-def456.js",
            "src": "src/main.ts",
            "isEntry": True,
            "css": ["assets/main-def456.css"],
            "imports": ["src/shared.ts"],
        },
    }
    manifest_dir = tmp_path / ".vite"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    return manifest_path


@pytest.fixture
def csp_violation_payload() -> dict[str, Any]:
    """Return a representative browser CSP violation JSON report payload.

    Returns:
        A dictionary formatted according to the standard ``csp-report`` schema.
    """
    return {
        "csp-report": {
            "document-uri": "https://sudoku.example/puzzles/",
            "referrer": "https://sudoku.example/",
            "violated-directive": "script-src 'self'",
            "effective-directive": "script-src",
            "blocked-uri": "https://evil.example/inject.js",
            "source-file": "https://sudoku.example/puzzles/",
            "line-number": 42,
            "column-number": 7,
            "disposition": "enforce",
        },
    }
