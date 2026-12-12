"""Immutable domain models and enums for Classic and Killer Sudoku puzzles."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from sudoku_engine.constraints import VariantModifier
from sudoku_engine.exceptions import PuzzleValidationError

__all__ = [
    "ALL_DIGITS_MASK",
    "BOARD_SIZE",
    "BOX_SIZE",
    "CELL_COUNT",
    "FULL_BOARD_SUM",
    "CandidateElimination",
    "CellCoord",
    "CellPlacement",
    "DifficultyReport",
    "DifficultyTier",
    "KillerCage",
    "PuzzleVariant",
    "SolveResult",
    "SolveStatus",
    "SolveStep",
    "SolverTelemetry",
    "SudokuPuzzle",
    "TechniqueName",
]

BOARD_SIZE: Final[int] = 9
BOX_SIZE: Final[int] = 3
CELL_COUNT: Final[int] = 81
FULL_BOARD_SUM: Final[int] = 405
ALL_DIGITS_MASK: Final[int] = 0b111111111


class PuzzleVariant(StrEnum):
    """Supported Sudoku rule variants."""

    CLASSIC = "classic"
    KILLER = "killer"


class SolveStatus(StrEnum):
    """Exact outcome classification produced by a Sudoku solver run."""

    SOLVED_UNIQUE = "solved_unique"
    SOLVED_MULTIPLE = "solved_multiple"
    UNSOLVABLE = "unsolvable"
    TIMEOUT = "timeout"


class DifficultyTier(StrEnum):
    """Human-meaningful puzzle difficulty tiers ordered easiest to hardest."""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    EXPERT = "expert"
    DIABOLICAL = "diabolical"


class TechniqueName(StrEnum):
    """Named human-style logical techniques and fallback search identifiers."""

    SINGLE_CELL_CAGE = "single_cell_cage"
    NAKED_SINGLE = "naked_single"
    CAGE_LAST_CELL = "cage_last_cell"
    HIDDEN_SINGLE = "hidden_single"
    UNIQUE_CAGE_COMBINATION = "unique_cage_combination"
    RULE_OF_45 = "rule_of_45"
    CAGE_COMBINATION_PRUNING = "cage_combination_pruning"
    POINTING_PAIR = "pointing_pair"
    BOX_LINE_REDUCTION = "box_line_reduction"
    NAKED_PAIR = "naked_pair"
    NAKED_TRIPLE = "naked_triple"
    HIDDEN_PAIR = "hidden_pair"
    HIDDEN_TRIPLE = "hidden_triple"
    CAGE_SPLITTING = "cage_splitting"
    NAKED_CAGE_SUBSET = "naked_cage_subset"
    X_WING = "x_wing"
    FALLBACK_SEARCH = "fallback_search"


def _is_strict_int(value: object) -> bool:
    """Return True when ``value`` is an ``int`` and not a ``bool``."""
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_grid_string(raw: str) -> tuple[int, ...]:
    """Parse an 81-character grid string of digits ``0-9`` or ``.`` into ints.

    Args:
        raw: Puzzle grid string; whitespace characters are stripped before parsing.

    Returns:
        An 81-element tuple of integers in ``0..9``.

    Raises:
        PuzzleValidationError: If the stripped string does not have length 81 or
            contains characters outside ``0-9`` and ``.``.
    """
    cleaned = "".join(raw.split())
    errors: list[str] = []
    if len(cleaned) != CELL_COUNT:
        errors.append(
            f"Grid string must contain exactly {CELL_COUNT} cells after stripping "
            f"whitespace, got {len(cleaned)}."
        )
    invalid_chars = sorted({ch for ch in cleaned if ch not in "0123456789."})
    if invalid_chars:
        errors.append(f"Grid string contains invalid character(s): {', '.join(invalid_chars)}.")
    if errors:
        raise PuzzleValidationError(errors)
    return tuple(0 if ch == "." else int(ch) for ch in cleaned)


def _parse_grid_sequence(raw_grid: Sequence[object]) -> tuple[int, ...]:
    """Parse a flat 81-int sequence or nested 9x9 sequence into a grid tuple.

    Args:
        raw_grid: Either an 81-element sequence of ints or a 9x9 nested sequence.

    Returns:
        An 81-element tuple of integers in ``0..9``.

    Raises:
        PuzzleValidationError: If dimensions or cell values are invalid.
    """
    if len(raw_grid) == BOARD_SIZE and all(
        isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray))
        for item in raw_grid
    ):
        flattened: list[int] = []
        errors: list[str] = []
        for row_idx, row in enumerate(raw_grid):
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes, bytearray)):
                errors.append(f"Grid row {row_idx} must be a sequence of {BOARD_SIZE} integers.")
                continue
            if len(row) != BOARD_SIZE:
                errors.append(f"Grid row {row_idx} must have length {BOARD_SIZE}, got {len(row)}.")
                continue
            for col_idx, cell in enumerate(row):
                if not isinstance(cell, int) or isinstance(cell, bool):
                    errors.append(
                        f"Grid cell R{row_idx + 1}C{col_idx + 1} must be an integer in 0..9, "
                        f"got {cell!r}."
                    )
                elif not (0 <= cell <= BOARD_SIZE):
                    errors.append(
                        f"Grid cell R{row_idx + 1}C{col_idx + 1} must be in 0..9, got {cell}."
                    )
                else:
                    flattened.append(cell)
        if errors:
            raise PuzzleValidationError(errors)
        return tuple(flattened)

    if len(raw_grid) == CELL_COUNT:
        values: list[int] = []
        errors = []
        for idx, cell in enumerate(raw_grid):
            if not isinstance(cell, int) or isinstance(cell, bool):
                errors.append(f"Grid cell at index {idx} must be an integer in 0..9, got {cell!r}.")
            elif not (0 <= cell <= BOARD_SIZE):
                errors.append(f"Grid cell at index {idx} must be in 0..9, got {cell}.")
            else:
                values.append(cell)
        if errors:
            raise PuzzleValidationError(errors)
        return tuple(values)

    msg = (
        f"Grid sequence must be either {CELL_COUNT} flat integers or a "
        f"{BOARD_SIZE}x{BOARD_SIZE} nested sequence, got length {len(raw_grid)}."
    )
    raise PuzzleValidationError(msg)


@dataclass(frozen=True, slots=True, order=True)
class CellCoord:
    """Zero-indexed row and column coordinate on a 9x9 Sudoku board.

    Attributes:
        row: Zero-indexed row in ``0..8``.
        col: Zero-indexed column in ``0..8``.
    """

    row: int
    col: int

    def __post_init__(self) -> None:
        """Validate that row and column are integers in ``0..8``."""
        if not _is_strict_int(self.row) or not (0 <= self.row < BOARD_SIZE):
            msg = f"Cell row must be an integer in 0..{BOARD_SIZE - 1}, got {self.row!r}."
            raise ValueError(msg)
        if not _is_strict_int(self.col) or not (0 <= self.col < BOARD_SIZE):
            msg = f"Cell col must be an integer in 0..{BOARD_SIZE - 1}, got {self.col!r}."
            raise ValueError(msg)

    @property
    def index(self) -> int:
        """Return the row-major flat index in ``0..80``."""
        return self.row * BOARD_SIZE + self.col

    @property
    def box(self) -> int:
        """Return the zero-indexed 3x3 box number in ``0..8``."""
        return (self.row // BOX_SIZE) * BOX_SIZE + (self.col // BOX_SIZE)

    @property
    def label(self) -> str:
        """Return the 1-indexed human-readable cell label (``R1C1``..``R9C9``)."""
        return f"R{self.row + 1}C{self.col + 1}"

    @classmethod
    def from_index(cls, index: int) -> CellCoord:
        """Construct a ``CellCoord`` from a row-major flat index in ``0..80``.

        Args:
            index: Zero-indexed flat board position in ``0..80``.

        Returns:
            Corresponding ``CellCoord`` instance.

        Raises:
            ValueError: If ``index`` is a boolean, non-integer, or outside ``0..80``.
        """
        if not _is_strict_int(index) or not (0 <= index < CELL_COUNT):
            msg = f"Cell index must be an integer in 0..{CELL_COUNT - 1}, got {index!r}."
            raise ValueError(msg)
        row, col = divmod(index, BOARD_SIZE)
        return cls(row=row, col=col)


@dataclass(frozen=True, slots=True)
class KillerCage:
    """Immutable Killer Sudoku cage grouping cells with an arithmetic sum target.

    Attributes:
        cells: Tuple of cell coordinates belonging to this cage.
        target_sum: Required sum of distinct digits placed within ``cells``.
    """

    cells: tuple[CellCoord, ...]
    target_sum: int

    @property
    def size(self) -> int:
        """Return the number of cells in this cage."""
        return len(self.cells)

    @property
    def top_left(self) -> CellCoord:
        """Return the lexicographically smallest (top-most, then left-most) cell.

        Returns:
            Minimum ``CellCoord`` in ``self.cells``.

        Raises:
            ValueError: If the cage contains no cells.
        """
        if not self.cells:
            msg = "Cannot determine top_left for an empty KillerCage."
            raise ValueError(msg)
        return min(self.cells)

    def normalized(self) -> KillerCage:
        """Return a copy of this cage with ``cells`` sorted in coordinate order.

        Returns:
            A new ``KillerCage`` whose ``cells`` are sorted ascending by ``(row, col)``.
        """
        return KillerCage(cells=tuple(sorted(self.cells)), target_sum=self.target_sum)

    def to_dict(self) -> dict[str, object]:
        """Serialize this cage to a JSON-compatible dictionary.

        Returns:
            Dictionary containing ``cells`` as ``[row, col]`` pairs and ``target_sum``.
        """
        return {
            "cells": [[cell.row, cell.col] for cell in self.cells],
            "target_sum": self.target_sum,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> KillerCage:
        """Deserialize a ``KillerCage`` from a mapping.

        Supports ``cells`` encoded as ``[row, col]`` sequences, ``{"row": r, "col": c}``
        mappings, or existing ``CellCoord`` objects, and accepts either ``target_sum``
        or ``sum`` for the cage sum key.

        Args:
            data: Mapping representing a single Killer cage.

        Returns:
            Parsed ``KillerCage`` instance.

        Raises:
            PuzzleValidationError: If required keys are missing, keys conflict, or
                cell coordinates / target sum have invalid types or ranges.
        """
        if not isinstance(data, Mapping):
            msg = f"Killer cage entry must be a mapping, got {type(data).__name__}."
            raise PuzzleValidationError(msg)

        has_target_sum = "target_sum" in data
        has_sum = "sum" in data
        if not has_target_sum and not has_sum:
            raise PuzzleValidationError("Killer cage mapping must include 'target_sum' or 'sum'.")

        raw_sum: object
        if has_target_sum and has_sum:
            raw_target = data["target_sum"]
            raw_alias = data["sum"]
            if not isinstance(raw_target, int) or isinstance(raw_target, bool):
                raise PuzzleValidationError(
                    f"Cage 'target_sum' must be an integer, got {raw_target!r}."
                )
            if not isinstance(raw_alias, int) or isinstance(raw_alias, bool):
                raise PuzzleValidationError(f"Cage 'sum' must be an integer, got {raw_alias!r}.")
            if raw_target != raw_alias:
                raise PuzzleValidationError(
                    f"Cage has conflicting 'target_sum' ({raw_target}) and 'sum' ({raw_alias})."
                )
            raw_sum = raw_target
        elif has_target_sum:
            raw_sum = data["target_sum"]
        else:
            raw_sum = data["sum"]

        if not isinstance(raw_sum, int) or isinstance(raw_sum, bool):
            raise PuzzleValidationError(f"Cage target sum must be an integer, got {raw_sum!r}.")

        if "cells" not in data:
            raise PuzzleValidationError("Killer cage mapping must include 'cells'.")

        raw_cells = data["cells"]
        if not isinstance(raw_cells, Sequence) or isinstance(raw_cells, (str, bytes, bytearray)):
            raise PuzzleValidationError(
                f"Cage 'cells' must be a sequence of coordinates, got {type(raw_cells).__name__}."
            )

        parsed_cells: list[CellCoord] = []
        for idx, item in enumerate(raw_cells):
            if isinstance(item, CellCoord):
                parsed_cells.append(item)
                continue
            if isinstance(item, Mapping):
                raw_row = item.get("row")
                raw_col = item.get("col")
                if (
                    not isinstance(raw_row, int)
                    or isinstance(raw_row, bool)
                    or not isinstance(raw_col, int)
                    or isinstance(raw_col, bool)
                ):
                    raise PuzzleValidationError(
                        f"Cage cell {idx} mapping must have integer 'row' and 'col', got {item!r}."
                    )
                try:
                    parsed_cells.append(CellCoord(row=raw_row, col=raw_col))
                except ValueError as exc:
                    raise PuzzleValidationError(f"Cage cell {idx} is invalid: {exc}") from exc
                continue
            if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
                if len(item) != 2:
                    raise PuzzleValidationError(
                        f"Cage cell {idx} coordinate pair must have length 2, got {len(item)}."
                    )
                raw_row = item[0]
                raw_col = item[1]
                if (
                    not isinstance(raw_row, int)
                    or isinstance(raw_row, bool)
                    or not isinstance(raw_col, int)
                    or isinstance(raw_col, bool)
                ):
                    raise PuzzleValidationError(
                        f"Cage cell {idx} pair must contain two integers, got {item!r}."
                    )
                try:
                    parsed_cells.append(CellCoord(row=raw_row, col=raw_col))
                except ValueError as exc:
                    raise PuzzleValidationError(f"Cage cell {idx} is invalid: {exc}") from exc
                continue
            raise PuzzleValidationError(
                f"Cage cell {idx} must be a [row, col] pair or {{'row', 'col'}} mapping, "
                f"got {type(item).__name__}."
            )

        return cls(cells=tuple(parsed_cells), target_sum=raw_sum)


@dataclass(frozen=True, slots=True)
class SudokuPuzzle:
    """Immutable representation of a Classic or Killer Sudoku puzzle.

    Attributes:
        grid: Row-major tuple of 81 integers where ``0`` represents an empty cell
            and ``1..9`` represent given clues.
        variant: Rule variant (``PuzzleVariant.CLASSIC`` or ``PuzzleVariant.KILLER``).
        cages: Tuple of ``KillerCage`` constraints (empty for Classic puzzles).
        require_full_cage_coverage: When ``True`` on Killer puzzles, validation
            enforces that cages partition all 81 cells and sum to ``405``.
        modifiers: Optional frozenset of composable :class:`VariantModifier` rules
            (e.g., Diagonal, Anti-Knight, Anti-King).
    """

    grid: tuple[int, ...] = (0,) * CELL_COUNT
    variant: PuzzleVariant = PuzzleVariant.CLASSIC
    cages: tuple[KillerCage, ...] = ()
    require_full_cage_coverage: bool = True
    modifiers: frozenset[VariantModifier] = frozenset()

    @classmethod
    def from_string(cls, raw: str) -> SudokuPuzzle:
        """Create a Classic ``SudokuPuzzle`` from an 81-character grid string.

        Whitespace is stripped prior to parsing. Empty cells may be encoded as
        either ``'0'`` or ``'.'``.

        Args:
            raw: Input puzzle string containing 81 cell characters.

        Returns:
            Parsed Classic ``SudokuPuzzle``.

        Raises:
            PuzzleValidationError: If ``raw`` is not a string, does not have 81
                non-whitespace characters, or contains characters outside ``0-9``/``.``.
        """
        if not isinstance(raw, str):
            msg = f"Puzzle grid string must be a str, got {type(raw).__name__}."
            raise PuzzleValidationError(msg)
        grid = _parse_grid_string(raw)
        return cls(grid=grid, variant=PuzzleVariant.CLASSIC)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> SudokuPuzzle:
        """Create a ``SudokuPuzzle`` from a structured dictionary payload.

        Supports ``grid`` as an 81-character string, a flat 81-int sequence, or
        a nested 9x9 sequence. For Killer puzzles (``variant == "killer"``),
        omitting ``grid`` defaults it to 81 zeros.

        Args:
            data: Mapping containing puzzle fields (``grid``, optional ``variant``,
                ``cages``, ``require_full_cage_coverage``, and ``modifiers``).

        Returns:
            Parsed ``SudokuPuzzle`` instance.

        Raises:
            PuzzleValidationError: If any field has an invalid type, value, or shape.
        """
        if not isinstance(data, Mapping):
            msg = f"Puzzle payload must be a mapping, got {type(data).__name__}."
            raise PuzzleValidationError(msg)

        variant = PuzzleVariant.CLASSIC
        if "variant" in data and data["variant"] is not None:
            raw_variant = data["variant"]
            if isinstance(raw_variant, PuzzleVariant):
                variant = raw_variant
            elif isinstance(raw_variant, str):
                try:
                    variant = PuzzleVariant(raw_variant)
                except ValueError as exc:
                    raise PuzzleValidationError(
                        f"Unsupported puzzle variant {raw_variant!r}; expected 'classic' or "
                        "'killer'."
                    ) from exc
            else:
                raise PuzzleValidationError(
                    f"Puzzle 'variant' must be a string, got {type(raw_variant).__name__}."
                )

        if "grid" not in data or data["grid"] is None:
            if variant is PuzzleVariant.KILLER:
                grid: tuple[int, ...] = (0,) * CELL_COUNT
            else:
                raise PuzzleValidationError("Classic puzzle mapping must include 'grid'.")
        else:
            raw_grid = data["grid"]
            if isinstance(raw_grid, str):
                grid = _parse_grid_string(raw_grid)
            elif isinstance(raw_grid, Sequence) and not isinstance(
                raw_grid, (str, bytes, bytearray)
            ):
                grid = _parse_grid_sequence(raw_grid)
            else:
                raise PuzzleValidationError(
                    "Puzzle 'grid' must be an 81-char string, 81-int sequence, or 9x9 nested "
                    f"sequence, got {type(raw_grid).__name__}."
                )

        cages: tuple[KillerCage, ...] = ()
        if "cages" in data and data["cages"] is not None:
            raw_cages = data["cages"]
            if not isinstance(raw_cages, Sequence) or isinstance(
                raw_cages, (str, bytes, bytearray)
            ):
                raise PuzzleValidationError(
                    f"Puzzle 'cages' must be a sequence, got {type(raw_cages).__name__}."
                )
            parsed_cages: list[KillerCage] = []
            for idx, item in enumerate(raw_cages):
                if isinstance(item, KillerCage):
                    parsed_cages.append(item)
                elif isinstance(item, Mapping):
                    parsed_cages.append(KillerCage.from_dict(item))
                else:
                    raise PuzzleValidationError(
                        f"Cage entry at index {idx} must be a mapping or KillerCage, "
                        f"got {type(item).__name__}."
                    )
            cages = tuple(parsed_cages)

        require_full_cage_coverage = True
        if "require_full_cage_coverage" in data:
            raw_req = data["require_full_cage_coverage"]
            if not isinstance(raw_req, bool):
                raise PuzzleValidationError(
                    "Puzzle 'require_full_cage_coverage' must be a bool, "
                    f"got {type(raw_req).__name__}."
                )
            require_full_cage_coverage = raw_req

        modifiers: frozenset[VariantModifier] = frozenset()
        if "modifiers" in data and data["modifiers"] is not None:
            raw_modifiers = data["modifiers"]
            if isinstance(raw_modifiers, (str, bytes, bytearray)) or not isinstance(
                raw_modifiers, (Sequence, set, frozenset)
            ):
                raise PuzzleValidationError(
                    "Puzzle 'modifiers' must be a sequence or set of modifier names, "
                    f"got {type(raw_modifiers).__name__}."
                )
            parsed_modifiers: set[VariantModifier] = set()
            valid_names = ", ".join(repr(m.value) for m in VariantModifier)
            for item in raw_modifiers:
                if isinstance(item, VariantModifier):
                    parsed_modifiers.add(item)
                elif isinstance(item, str):
                    try:
                        parsed_modifiers.add(VariantModifier(item))
                    except ValueError as exc:
                        raise PuzzleValidationError(
                            f"Unsupported variant modifier {item!r}; expected one of {valid_names}."
                        ) from exc
                else:
                    raise PuzzleValidationError(
                        "Puzzle modifier entry must be a string or VariantModifier, "
                        f"got {type(item).__name__}."
                    )
            modifiers = frozenset(parsed_modifiers)

        return cls(
            grid=grid,
            variant=variant,
            cages=cages,
            require_full_cage_coverage=require_full_cage_coverage,
            modifiers=modifiers,
        )

    def to_string(self) -> str:
        """Serialize the puzzle grid as an 81-character string using ``'0'`` for empties.

        Returns:
            Row-major string of digit characters.
        """
        return "".join(str(value) for value in self.grid)

    def to_dict(self) -> dict[str, object]:
        """Serialize this puzzle to a JSON-compatible dictionary.

        Returns:
            Dictionary representation suitable for JSON encoding and ``from_dict``.
        """
        payload: dict[str, object] = {
            "variant": self.variant.value,
            "grid": self.to_string(),
            "cages": [cage.to_dict() for cage in self.cages],
            "require_full_cage_coverage": self.require_full_cage_coverage,
        }
        if self.modifiers:
            payload["modifiers"] = sorted(modifier.value for modifier in self.modifiers)
        return payload

    def canonical_hash(self) -> str:
        """Return the canonical SHA-256 hex digest identifying this puzzle.

        Delegates to :func:`sudoku_engine.validation.canonical_puzzle_hash`.

        Returns:
            64-character lowercase hexadecimal SHA-256 digest.
        """
        from sudoku_engine.validation import canonical_puzzle_hash

        return canonical_puzzle_hash(self)

    def value_at(self, coord: CellCoord) -> int:
        """Return the grid value (``0`` for empty or ``1..9``) at ``coord``.

        Args:
            coord: Board coordinate to inspect.

        Returns:
            Integer cell value at ``coord``.
        """
        return self.grid[coord.index]


@dataclass(frozen=True, slots=True)
class SolverTelemetry:
    """Performance and search-tree telemetry emitted by a solver invocation.

    Attributes:
        elapsed_ms: Wall-clock duration in milliseconds.
        nodes_explored: Number of search nodes visited during backtracking.
        backtracks: Number of dead-end branches backtracked.
        propagation_steps: Number of constraint propagation deductions applied.
    """

    elapsed_ms: float
    nodes_explored: int
    backtracks: int
    propagation_steps: int


@dataclass(frozen=True, slots=True)
class SolveResult:
    """Immutable outcome returned by an exact Classic or Killer Sudoku solver.

    Attributes:
        status: Exact termination status (unique, multiple, unsolvable, timeout).
        solutions: Tuple of discovered 81-int solution grids (up to ``max_solutions``).
        telemetry: Search and timing metrics recorded during solving.
    """

    status: SolveStatus
    solutions: tuple[tuple[int, ...], ...]
    telemetry: SolverTelemetry

    @property
    def solution(self) -> tuple[int, ...] | None:
        """Return the first discovered solution grid, or ``None`` if none found."""
        return self.solutions[0] if self.solutions else None

    @property
    def is_unique(self) -> bool:
        """Return ``True`` only when the puzzle has a verified unique solution."""
        return self.status is SolveStatus.SOLVED_UNIQUE and len(self.solutions) == 1

    @property
    def solution_count(self) -> int:
        """Return the number of distinct solutions captured in ``self.solutions``."""
        return len(self.solutions)


@dataclass(frozen=True, slots=True)
class CellPlacement:
    """A single deduced digit placement within a human-logic solve step.

    Attributes:
        coord: Target board coordinate.
        digit: Digit in ``1..9`` placed at ``coord``.
    """

    coord: CellCoord
    digit: int

    def __post_init__(self) -> None:
        """Validate that ``digit`` is an integer in ``1..9``."""
        if not _is_strict_int(self.digit) or not (1 <= self.digit <= BOARD_SIZE):
            msg = f"Placement digit must be an integer in 1..{BOARD_SIZE}, got {self.digit!r}."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class CandidateElimination:
    """A set of candidate digits removed from a single cell in a solve step.

    Attributes:
        coord: Target board coordinate.
        digits: Tuple of eliminated candidate digits in ``1..9``.
    """

    coord: CellCoord
    digits: tuple[int, ...]

    def __post_init__(self) -> None:
        """Validate that every eliminated candidate digit is an integer in ``1..9``."""
        for digit in self.digits:
            if not _is_strict_int(digit) or not (1 <= digit <= BOARD_SIZE):
                msg = f"Eliminated digit must be an integer in 1..{BOARD_SIZE}, got {digit!r}."
                raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SolveStep:
    """A single human-style logical deduction step emitted for hints/walkthroughs.

    Attributes:
        technique: Identifier of the logical technique applied.
        difficulty_weight: Numeric difficulty contribution for this step.
        placements: Cell digit placements deduced in this step.
        eliminations: Candidate digit eliminations deduced in this step.
        highlight_cells: Cells to highlight visually when explaining this step.
        highlight_cages: Zero-based indices of cages to highlight in the UI.
        explanation: Human-readable description of the logical deduction.
    """

    technique: TechniqueName
    difficulty_weight: int
    placements: tuple[CellPlacement, ...]
    eliminations: tuple[CandidateElimination, ...]
    highlight_cells: tuple[CellCoord, ...]
    highlight_cages: tuple[int, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class DifficultyReport:
    """Deterministic difficulty grading summary for a uniquely solvable puzzle.

    Attributes:
        tier: Classified human difficulty tier.
        score: Aggregate numeric difficulty score.
        technique_counts: Mapping from applied technique to occurrence count.
        required_backtracking: Whether exact search fallback was required to finish.
        elapsed_ms: Total grading wall-clock duration in milliseconds.
    """

    tier: DifficultyTier
    score: int
    technique_counts: dict[TechniqueName, int]
    required_backtracking: bool
    elapsed_ms: float
