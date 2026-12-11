"""Pure-Python import and export helpers for Classic and Killer Sudoku puzzles."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Final

from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.models import (
    BOARD_SIZE,
    CELL_COUNT,
    CellCoord,
    KillerCage,
    PuzzleVariant,
    SudokuPuzzle,
)
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "MAX_IMPORT_TEXT_BYTES",
    "export_classic_string",
    "export_killer_json",
    "parse_classic_string",
    "parse_killer_json",
    "parse_puzzle_text",
]

logger = logging.getLogger(__name__)

MAX_IMPORT_TEXT_BYTES: Final[int] = 64 * 1024

_CLASSIC_DIGIT_CHARS: Final[frozenset[str]] = frozenset("0123456789.")
_CLASSIC_BOX_ART_CHARS: Final[frozenset[str]] = frozenset("|+-_")
_RC_COORD_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[Rr]([1-9])[Cc]([1-9])$")
_INT_STRING_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[+-]?\d+$")
_CAGE_SUM_KEYS: Final[tuple[str, ...]] = ("target_sum", "sum", "value")


def _is_strict_int(value: object) -> bool:
    """Return True when ``value`` is an ``int`` and not a ``bool``."""
    return isinstance(value, int) and not isinstance(value, bool)


def _check_text_size(raw: str, *, label: str) -> None:
    """Verify that ``raw`` is a non-empty string within ``MAX_IMPORT_TEXT_BYTES``.

    Args:
        raw: Raw text payload to inspect.
        label: Human-readable format name used in error messages.

    Raises:
        PuzzleValidationError: If ``raw`` is not a ``str``, is empty/whitespace,
            or exceeds ``MAX_IMPORT_TEXT_BYTES`` UTF-8 bytes.
    """
    if not isinstance(raw, str):
        raise PuzzleValidationError(f"{label} input must be a string, got {type(raw).__name__}.")
    byte_length = len(raw.encode("utf-8"))
    if byte_length > MAX_IMPORT_TEXT_BYTES:
        raise PuzzleValidationError(
            f"{label} input exceeds maximum allowed size of {MAX_IMPORT_TEXT_BYTES} bytes "
            f"(got {byte_length} bytes)."
        )
    if not raw.strip():
        raise PuzzleValidationError(f"{label} input must not be empty.")


def parse_classic_string(raw: str) -> SudokuPuzzle:
    """Parse a Classic Sudoku puzzle from compact, formatted, or box-art text.

    Accepts 81-character strings using ``0-9`` and ``.``, whitespace-formatted
    9x9 grids, and ASCII box-art grids using ``|``, ``+``, ``-``, and ``_``
    separators. Any other character raises :class:`PuzzleValidationError` with
    line and column details.

    Args:
        raw: Classic Sudoku text representation.

    Returns:
        Validated Classic :class:`SudokuPuzzle`.

    Raises:
        PuzzleValidationError: If the input is empty, oversized, contains stray
            characters, does not contain 81 cells, or violates Classic Sudoku rules.
    """
    _check_text_size(raw, label="Classic puzzle")

    digits: list[int] = []
    errors: list[str] = []

    for line_no, line in enumerate(raw.splitlines(), start=1):
        for col_no, ch in enumerate(line, start=1):
            if ch in _CLASSIC_DIGIT_CHARS:
                digits.append(0 if ch == "." else int(ch))
            elif ch.isspace() or ch in _CLASSIC_BOX_ART_CHARS:
                continue
            else:
                errors.append(f"Invalid character {ch!r} on line {line_no}, column {col_no}.")

    if errors:
        raise PuzzleValidationError(errors)

    if not digits:
        raise PuzzleValidationError("Classic puzzle input contains no cell digits.")

    if len(digits) != CELL_COUNT:
        raise PuzzleValidationError(
            f"Classic puzzle must contain exactly {CELL_COUNT} cells, got {len(digits)}."
        )

    puzzle = SudokuPuzzle(grid=tuple(digits), variant=PuzzleVariant.CLASSIC)
    assert_valid_puzzle(puzzle)
    logger.debug(
        "Parsed Classic Sudoku puzzle from text",
        extra={"event": "parse_classic_string", "clue_count": sum(1 for d in digits if d != 0)},
    )
    return puzzle


def _parse_int_or_numeric_str(value: object) -> int | None:
    """Convert a strict ``int`` or integer ``str`` into an ``int``, else ``None``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if _INT_STRING_PATTERN.fullmatch(stripped):
            return int(stripped)
    return None


def _parse_fpuzzles_cell(
    cell: Mapping[str, object], row_idx: int, col_idx: int
) -> tuple[int, str | None]:
    """Parse a single F-Puzzles / SudokuPad cell object into a digit in ``0..9``.

    Args:
        cell: Mapping representing one cell in a 9x9 grid.
        row_idx: Zero-indexed row coordinate.
        col_idx: Zero-indexed column coordinate.

    Returns:
        Tuple of ``(digit, error_message)`` where ``error_message`` is ``None``
        when parsing succeeds.
    """
    label = f"R{row_idx + 1}C{col_idx + 1}"
    given_flag: bool | None = None
    if "given" in cell and cell["given"] is not None:
        raw_given = cell["given"]
        if not isinstance(raw_given, bool):
            return (
                0,
                f"Grid cell {label} 'given' flag must be a boolean, got {raw_given!r}.",
            )
        given_flag = raw_given

    if given_flag is False:
        return (0, None)

    raw_value = cell.get("value")
    if raw_value is None or raw_value == "":
        if given_flag is True:
            return (0, f"Grid cell {label} is marked given=True but has no 'value'.")
        return (0, None)

    parsed_value = _parse_int_or_numeric_str(raw_value)
    if parsed_value is None or not (0 <= parsed_value <= BOARD_SIZE):
        return (
            0,
            f"Grid cell {label} 'value' must be an integer in 0..9, got {raw_value!r}.",
        )
    return (parsed_value, None)


def _parse_killer_grid(raw_grid: object) -> tuple[tuple[int, ...] | None, list[str]]:
    """Parse the optional ``grid`` field of a Killer Sudoku JSON payload.

    Supports 81-char strings, flat 81-int lists, 9x9 int lists, and F-Puzzles
    9x9 lists of cell dictionaries (e.g. ``{"value": 5, "given": true}``).

    Args:
        raw_grid: Raw ``grid`` value from the JSON mapping.

    Returns:
        Pair ``(grid_tuple, errors)``. ``grid_tuple`` is ``None`` when ``errors``
        is non-empty.
    """
    if isinstance(raw_grid, str):
        cleaned = "".join(raw_grid.split())
        errors: list[str] = []
        if len(cleaned) != CELL_COUNT:
            errors.append(
                f"Grid string must contain exactly {CELL_COUNT} cells after stripping "
                f"whitespace, got {len(cleaned)}."
            )
        invalid_chars = sorted({ch for ch in cleaned if ch not in _CLASSIC_DIGIT_CHARS})
        if invalid_chars:
            errors.append(f"Grid string contains invalid character(s): {', '.join(invalid_chars)}.")
        if errors:
            return (None, errors)
        return (tuple(0 if ch == "." else int(ch) for ch in cleaned), [])

    if not isinstance(raw_grid, Sequence) or isinstance(raw_grid, (str, bytes, bytearray)):
        return (
            None,
            [
                "Puzzle 'grid' must be an 81-char string, 81-int list, 9x9 int list, "
                f"or 9x9 cell-object list, got {type(raw_grid).__name__}."
            ],
        )

    if len(raw_grid) == BOARD_SIZE and all(
        isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray))
        for item in raw_grid
    ):
        flattened: list[int] = []
        errors = []
        for row_idx, row in enumerate(raw_grid):
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes, bytearray)):
                errors.append(f"Grid row {row_idx} must be a sequence of length {BOARD_SIZE}.")
                continue
            if len(row) != BOARD_SIZE:
                errors.append(f"Grid row {row_idx} must have length {BOARD_SIZE}, got {len(row)}.")
                continue
            for col_idx, cell in enumerate(row):
                if isinstance(cell, Mapping):
                    digit, err = _parse_fpuzzles_cell(cell, row_idx, col_idx)
                    if err is not None:
                        errors.append(err)
                    else:
                        flattened.append(digit)
                elif isinstance(cell, int) and not isinstance(cell, bool):
                    if 0 <= cell <= BOARD_SIZE:
                        flattened.append(cell)
                    else:
                        errors.append(
                            f"Grid cell R{row_idx + 1}C{col_idx + 1} must be in 0..9, got {cell}."
                        )
                else:
                    errors.append(
                        f"Grid cell R{row_idx + 1}C{col_idx + 1} must be an integer in 0..9 "
                        f"or cell object, got {cell!r}."
                    )
        if errors:
            return (None, errors)
        return (tuple(flattened), [])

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
            return (None, errors)
        return (tuple(values), [])

    return (
        None,
        [
            f"Puzzle 'grid' sequence must have length {CELL_COUNT} (flat) or "
            f"{BOARD_SIZE}x{BOARD_SIZE} (nested), got length {len(raw_grid)}."
        ],
    )


def _parse_cage_cell(
    item: object,
    *,
    cage_idx: int,
    cell_idx: int,
) -> tuple[CellCoord | None, str | None]:
    """Parse one cage cell coordinate from string, pair, mapping, or ``CellCoord``.

    Supports:
    - ``CellCoord`` instance
    - 1-indexed ``"R<1-9>C<1-9>"`` string (case-insensitive)
    - 0-indexed ``[row, col]`` sequence of two ints
    - 0-indexed ``{"row": r, "col": c}`` mapping

    Args:
        item: Raw cell coordinate entry.
        cage_idx: Zero-indexed cage position for diagnostic messages.
        cell_idx: Zero-indexed cell position within the cage for diagnostics.

    Returns:
        Pair ``(coord, error_message)``.
    """
    prefix = f"Cage {cage_idx}, cell {cell_idx}"
    if isinstance(item, CellCoord):
        return (item, None)

    if isinstance(item, str):
        match = _RC_COORD_PATTERN.fullmatch(item.strip())
        if match is None:
            return (
                None,
                f"{prefix}: invalid R#C# coordinate {item!r} (expected 'R1C1'..'R9C9').",
            )
        row = int(match.group(1)) - 1
        col = int(match.group(2)) - 1
        return (CellCoord(row=row, col=col), None)

    if isinstance(item, Mapping):
        raw_row = item.get("row")
        raw_col = item.get("col")
        if (
            not isinstance(raw_row, int)
            or isinstance(raw_row, bool)
            or not isinstance(raw_col, int)
            or isinstance(raw_col, bool)
        ):
            return (
                None,
                f"{prefix}: mapping must contain integer 'row' and 'col', got {item!r}.",
            )
        try:
            return (CellCoord(row=raw_row, col=raw_col), None)
        except ValueError as exc:
            return (None, f"{prefix}: {exc}")

    if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
        if len(item) != 2:
            return (
                None,
                f"{prefix}: coordinate pair must have length 2, got {len(item)}.",
            )
        raw_row = item[0]
        raw_col = item[1]
        if (
            not isinstance(raw_row, int)
            or isinstance(raw_row, bool)
            or not isinstance(raw_col, int)
            or isinstance(raw_col, bool)
        ):
            return (
                None,
                f"{prefix}: coordinate pair must contain two integers, got {item!r}.",
            )
        try:
            return (CellCoord(row=raw_row, col=raw_col), None)
        except ValueError as exc:
            return (None, f"{prefix}: {exc}")

    return (
        None,
        f"{prefix}: expected 'R#C#' string, [row, col] pair, or {{'row', 'col'}} mapping, "
        f"got {type(item).__name__}.",
    )


def _parse_cage_entry(entry: object, *, cage_idx: int) -> tuple[KillerCage | None, list[str]]:
    """Parse a single Killer cage entry from canonical or community JSON.

    Args:
        entry: Raw cage mapping or ``KillerCage``.
        cage_idx: Zero-indexed position in the cages array.

    Returns:
        Pair ``(cage, errors)``. ``cage`` is ``None`` if any error occurred.
    """
    if isinstance(entry, KillerCage):
        return (entry, [])

    if not isinstance(entry, Mapping):
        return (
            None,
            [f"Cage {cage_idx} must be a mapping, got {type(entry).__name__}."],
        )

    errors: list[str] = []
    present_sum_keys = [key for key in _CAGE_SUM_KEYS if key in entry]
    parsed_sums: dict[str, int] = {}
    if not present_sum_keys:
        errors.append(f"Cage {cage_idx} must include one of 'target_sum', 'sum', or 'value'.")
    else:
        for key in present_sum_keys:
            raw_sum = entry[key]
            parsed_sum = _parse_int_or_numeric_str(raw_sum)
            if parsed_sum is None:
                errors.append(
                    f"Cage {cage_idx} '{key}' must be an integer or numeric string, "
                    f"got {raw_sum!r}."
                )
            else:
                parsed_sums[key] = parsed_sum
        unique_sums = set(parsed_sums.values())
        if len(unique_sums) > 1:
            details = ", ".join(f"{k}={v}" for k, v in parsed_sums.items())
            errors.append(f"Cage {cage_idx} has conflicting sum fields ({details}).")

    parsed_cells: list[CellCoord] = []
    if "cells" not in entry:
        errors.append(f"Cage {cage_idx} must include a 'cells' array.")
    else:
        raw_cells = entry["cells"]
        if not isinstance(raw_cells, Sequence) or isinstance(raw_cells, (str, bytes, bytearray)):
            errors.append(
                f"Cage {cage_idx} 'cells' must be a list of coordinates, "
                f"got {type(raw_cells).__name__}."
            )
        else:
            for cell_idx, item in enumerate(raw_cells):
                coord, cell_error = _parse_cage_cell(item, cage_idx=cage_idx, cell_idx=cell_idx)
                if cell_error is not None:
                    errors.append(cell_error)
                elif coord is not None:
                    parsed_cells.append(coord)

    if errors:
        return (None, errors)

    target_sum = next(iter(parsed_sums.values()))
    return (KillerCage(cells=tuple(parsed_cells), target_sum=target_sum), [])


def parse_killer_json(raw: str | Mapping[str, object]) -> SudokuPuzzle:
    """Parse a Killer Sudoku puzzle from canonical or community JSON schemas.

    Supports:
    - Canonical project schema: ``{"variant": "killer", "grid": "...",
      "cages": [{"cells": [[r, c], ...], "target_sum": N}]}``
    - Community F-Puzzles / SudokuPad schemas using ``cages`` or
      ``killercages``, cell coordinates as ``"R1C1"`` (1-indexed,
      case-insensitive), ``[r, c]`` (0-indexed), or ``{"row": r, "col": c}``,
      sum keys ``target_sum``, ``sum``, or ``value`` (int or numeric string),
      and optional ``grid`` (81-char string, 81-int list, 9x9 int list, or
      9x9 F-Puzzles cell-object list).

    Args:
        raw: JSON string or pre-decoded mapping representing a Killer puzzle.

    Returns:
        Validated Killer :class:`SudokuPuzzle`.

    Raises:
        PuzzleValidationError: If the payload is oversized, invalid JSON, has a
            malformed schema/coordinates/sums, or fails Killer Sudoku validation.
    """
    data: Mapping[str, object]
    if isinstance(raw, str):
        _check_text_size(raw, label="Killer puzzle JSON")
        try:
            decoded: object = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PuzzleValidationError(
                f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."
            ) from exc
        if not isinstance(decoded, Mapping):
            raise PuzzleValidationError(
                f"Killer puzzle JSON root must be an object, got {type(decoded).__name__}."
            )
        data = decoded
    elif isinstance(raw, Mapping):
        data = raw
    else:
        raise PuzzleValidationError(
            f"Killer puzzle input must be a JSON string or mapping, got {type(raw).__name__}."
        )

    errors: list[str] = []

    if "variant" in data and data["variant"] is not None:
        raw_variant = data["variant"]
        if isinstance(raw_variant, PuzzleVariant):
            if raw_variant is not PuzzleVariant.KILLER:
                errors.append(
                    f"Killer puzzle JSON expected variant 'killer', got {raw_variant.value!r}."
                )
        elif isinstance(raw_variant, str):
            if raw_variant.strip().lower() != PuzzleVariant.KILLER.value:
                errors.append(f"Killer puzzle JSON expected variant 'killer', got {raw_variant!r}.")
        else:
            errors.append(f"Puzzle 'variant' must be a string, got {type(raw_variant).__name__}.")

    if "size" in data and data["size"] is not None:
        raw_size = data["size"]
        if not _is_strict_int(raw_size) or raw_size != BOARD_SIZE:
            errors.append(
                f"Unsupported puzzle 'size' {raw_size!r}; only {BOARD_SIZE}x{BOARD_SIZE} "
                "puzzles are supported."
            )

    grid: tuple[int, ...] = (0,) * CELL_COUNT
    if "grid" in data and data["grid"] is not None:
        parsed_grid, grid_errors = _parse_killer_grid(data["grid"])
        if grid_errors:
            errors.extend(grid_errors)
        elif parsed_grid is not None:
            grid = parsed_grid

    has_cages = "cages" in data and data["cages"] is not None
    has_killercages = "killercages" in data and data["killercages"] is not None
    cages: list[KillerCage] = []
    if has_cages and has_killercages:
        errors.append("Killer puzzle JSON must not specify both 'cages' and 'killercages'.")
    elif not has_cages and not has_killercages:
        errors.append("Killer puzzle JSON must include a 'cages' or 'killercages' array.")
    else:
        cages_key = "cages" if has_cages else "killercages"
        raw_cages = data[cages_key]
        if not isinstance(raw_cages, Sequence) or isinstance(raw_cages, (str, bytes, bytearray)):
            errors.append(
                f"Puzzle '{cages_key}' must be an array of cages, got {type(raw_cages).__name__}."
            )
        else:
            for cage_idx, entry in enumerate(raw_cages):
                cage, cage_errors = _parse_cage_entry(entry, cage_idx=cage_idx)
                if cage_errors:
                    errors.extend(cage_errors)
                elif cage is not None:
                    cages.append(cage)

    require_full_cage_coverage = True
    if "require_full_cage_coverage" in data and data["require_full_cage_coverage"] is not None:
        raw_req = data["require_full_cage_coverage"]
        if not isinstance(raw_req, bool):
            errors.append(
                "Puzzle 'require_full_cage_coverage' must be a boolean, "
                f"got {type(raw_req).__name__}."
            )
        else:
            require_full_cage_coverage = raw_req

    if errors:
        raise PuzzleValidationError(errors)

    puzzle = SudokuPuzzle(
        grid=grid,
        variant=PuzzleVariant.KILLER,
        cages=tuple(cages),
        require_full_cage_coverage=require_full_cage_coverage,
    )
    assert_valid_puzzle(puzzle)
    logger.debug(
        "Parsed Killer Sudoku puzzle from JSON",
        extra={"event": "parse_killer_json", "cage_count": len(cages)},
    )
    return puzzle


def parse_puzzle_text(raw: str) -> SudokuPuzzle:
    """Auto-detect and parse a Classic text puzzle or Killer JSON puzzle.

    Inputs whose first non-whitespace character is ``'{'`` are delegated to
    :func:`parse_killer_json`; all other non-empty text inputs are delegated to
    :func:`parse_classic_string`.

    Args:
        raw: Raw puzzle text (Classic grid string/box-art or Killer JSON).

    Returns:
        Validated Classic or Killer :class:`SudokuPuzzle`.

    Raises:
        PuzzleValidationError: If the input is empty, oversized, or fails parsing
            or validation for the detected format.
    """
    _check_text_size(raw, label="Puzzle")
    if raw.lstrip().startswith("{"):
        return parse_killer_json(raw)
    return parse_classic_string(raw)


def export_classic_string(puzzle: SudokuPuzzle) -> str:
    """Export a validated Classic Sudoku puzzle as a compact 81-character string.

    Empty cells are encoded as ``'0'``.

    Args:
        puzzle: Classic :class:`SudokuPuzzle` to serialize.

    Returns:
        Row-major 81-character string of digits ``'0'..'9'``.

    Raises:
        PuzzleValidationError: If ``puzzle`` is not a Classic puzzle or fails
            structural validation.
    """
    if puzzle.variant is not PuzzleVariant.CLASSIC:
        raise PuzzleValidationError(
            "export_classic_string requires a Classic puzzle, "
            f"got variant {puzzle.variant.value!r}."
        )
    assert_valid_puzzle(puzzle)
    return puzzle.to_string()


def export_killer_json(puzzle: SudokuPuzzle, *, indent: int = 2) -> str:
    """Export a validated Killer Sudoku puzzle as canonical formatted JSON.

    Cages are normalized by sorting coordinates within each cage and sorting
    cages deterministically by their sorted coordinates and target sum.

    Args:
        puzzle: Killer :class:`SudokuPuzzle` to serialize.
        indent: Number of spaces for JSON indentation (defaults to ``2``).

    Returns:
        Canonical JSON string representing the Killer puzzle.

    Raises:
        PuzzleValidationError: If ``puzzle`` is not a Killer puzzle or fails
            structural validation.
    """
    if puzzle.variant is not PuzzleVariant.KILLER:
        raise PuzzleValidationError(
            f"export_killer_json requires a Killer puzzle, got variant {puzzle.variant.value!r}."
        )
    assert_valid_puzzle(puzzle)
    normalized_cages = sorted(
        (cage.normalized() for cage in puzzle.cages),
        key=lambda cage: (cage.cells, cage.target_sum),
    )
    payload: dict[str, object] = {
        "variant": PuzzleVariant.KILLER.value,
        "grid": puzzle.to_string(),
        "cages": [cage.to_dict() for cage in normalized_cages],
        "require_full_cage_coverage": puzzle.require_full_cage_coverage,
    }
    return json.dumps(payload, indent=indent)
