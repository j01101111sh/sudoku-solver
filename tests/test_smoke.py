"""Pure-Python smoke tests verifying package layout and project configuration."""

from __future__ import annotations

import re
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
    """Verify pyproject.toml enforces Python 3.15, Ruff docstrings, and ty settings."""
    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    project = data["project"]
    assert project["requires-python"] == ">=3.15,<3.16"

    ruff_lint = data["tool"]["ruff"]["lint"]
    for required_rule in ("E", "F", "I", "UP", "B", "SIM", "D", "T20", "S"):
        assert required_rule in ruff_lint["select"]

    test_ignores = ruff_lint["per-file-ignores"]["tests/**/*.py"]
    assert "S101" in test_ignores
    assert "D" not in test_ignores
    assert "D103" not in test_ignores

    ty_env = data["tool"]["ty"]["environment"]
    assert ty_env["python-version"] == "3.15"
    assert "./src" in ty_env["root"]


def test_dockerfile_python_images_match_requires_python() -> None:
    """Verify every python base image in the Dockerfile uses the pinned Python minor.

    A mismatched image (for example a Dependabot base image bump that is ahead of
    ``requires-python``) cannot install the locked environment.
    """
    root = Path(__file__).resolve().parent.parent
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    pinned_minor = data["tool"]["ty"]["environment"]["python-version"]

    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    python_images = re.findall(r"^FROM python:([0-9.]+)-slim\b", dockerfile, re.MULTILINE)

    assert python_images, "expected at least one python base image in the Dockerfile"
    assert all(tag == pinned_minor for tag in python_images)
