"""Pure-Python smoke tests verifying package layout and project configuration."""

from __future__ import annotations

import tomllib
from pathlib import Path

from sudoku_engine import PACKAGE_NAME, __version__, get_engine_info


def test_sudoku_engine_metadata() -> None:
    """Verify the pure-Python sudoku_engine package exposes expected metadata."""
    info = get_engine_info()
    assert PACKAGE_NAME == "sudoku_engine"
    assert __version__ == "0.1.0"
    assert info == {"name": "sudoku_engine", "version": "0.1.0"}


def test_pyproject_standards_configured() -> None:
    """Verify pyproject.toml enforces Python 3.14, Ruff docstrings, and ty settings."""
    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    project = data["project"]
    assert project["requires-python"] == ">=3.14,<3.15"

    ruff_lint = data["tool"]["ruff"]["lint"]
    for required_rule in ("E", "F", "I", "UP", "B", "SIM", "D", "T20", "S"):
        assert required_rule in ruff_lint["select"]

    test_ignores = ruff_lint["per-file-ignores"]["tests/**/*.py"]
    assert "S101" in test_ignores
    assert "D" not in test_ignores
    assert "D103" not in test_ignores

    ty_env = data["tool"]["ty"]["environment"]
    assert ty_env["python-version"] == "3.14"
    assert "./src" in ty_env["root"]
