"""Domain exception hierarchy for the pure-Python Sudoku solver engine."""

from __future__ import annotations

from collections.abc import Sequence

__all__ = [
    "NonUniquePuzzleError",
    "PuzzleValidationError",
    "SolverTimeoutError",
    "SudokuEngineError",
    "UnsolvablePuzzleError",
]


class SudokuEngineError(Exception):
    """Base exception for all domain errors raised by ``sudoku_engine``."""


class PuzzleValidationError(SudokuEngineError):
    """Raised when a Classic or Killer Sudoku puzzle fails validation or parsing.

    Attributes:
        errors: Immutable tuple of human-readable validation error messages.
    """

    errors: tuple[str, ...]

    def __init__(
        self,
        errors: str | Sequence[str],
        message: str | None = None,
    ) -> None:
        """Initialize the validation error with one or more diagnostic messages.

        Args:
            errors: A single error message string or a sequence of error strings.
            message: Optional custom summary message for the exception text.
        """
        if isinstance(errors, str):
            normalized: tuple[str, ...] = (errors,)
        else:
            normalized = tuple(errors)
        self.errors = normalized
        if message is not None:
            summary = message
        elif normalized:
            summary = "; ".join(normalized)
        else:
            summary = "Puzzle failed validation."
        super().__init__(summary)


class UnsolvablePuzzleError(SudokuEngineError):
    """Raised when a puzzle has zero valid solutions."""


class NonUniquePuzzleError(SudokuEngineError):
    """Raised when a puzzle has two or more distinct valid solutions."""


class SolverTimeoutError(SudokuEngineError):
    """Raised when a solver operation exceeds its configured time or node budget."""
