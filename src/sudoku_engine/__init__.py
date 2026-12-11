"""Pure-Python Classic and Killer Sudoku solver engine package.

This package intentionally has zero Django dependencies so it can be used
directly from Python, tested in isolation, or exposed via CLI.
"""

__all__ = ["PACKAGE_NAME", "__version__", "get_engine_info"]

PACKAGE_NAME = "sudoku_engine"
__version__ = "0.1.0"


def get_engine_info() -> dict[str, str]:
    """Return metadata describing the installed solver engine package.

    Returns:
        A mapping containing the package name and semantic version string.
    """
    return {
        "name": PACKAGE_NAME,
        "version": __version__,
    }
