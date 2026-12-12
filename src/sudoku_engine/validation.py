"""Structural validation and canonical SHA-256 fingerprinting for Sudoku puzzles."""

from __future__ import annotations

import hashlib
import json
import logging
from collections import deque
from collections.abc import Sequence

from sudoku_engine.combinations import digits_to_mask, get_cage_combination_masks
from sudoku_engine.constraints import VariantModifier, validate_modifier_givens
from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.models import (
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    FULL_BOARD_SUM,
    CellCoord,
    PuzzleVariant,
    SudokuPuzzle,
)

__all__ = [
    "MAX_CAGE_SUM",
    "MIN_CAGE_SUM",
    "are_cells_contiguous",
    "assert_valid_puzzle",
    "canonical_puzzle_hash",
    "validate_puzzle",
]

logger = logging.getLogger(__name__)

MIN_CAGE_SUM: dict[int, int] = {size: sum(range(1, size + 1)) for size in range(1, BOARD_SIZE + 1)}
MAX_CAGE_SUM: dict[int, int] = {
    size: sum(range(BOARD_SIZE + 1 - size, BOARD_SIZE + 1)) for size in range(1, BOARD_SIZE + 1)
}


def are_cells_contiguous(cells: Sequence[CellCoord]) -> bool:
    """Return whether ``cells`` form a single orthogonally connected component.

    Connectivity is evaluated using breadth-first search across 4-neighbor
    (up, down, left, right) adjacency. Empty sequences return ``False``.

    Args:
        cells: Sequence of board coordinates to check.

    Returns:
        ``True`` if all unique coordinates in ``cells`` are orthogonally
        connected; ``False`` otherwise (including when ``cells`` is empty).
    """
    if not cells:
        return False

    coord_set = {(cell.row, cell.col) for cell in cells}
    start = (cells[0].row, cells[0].col)
    visited: set[tuple[int, int]] = {start}
    queue: deque[tuple[int, int]] = deque([start])

    while queue:
        row, col = queue.popleft()
        for next_row, next_col in (
            (row - 1, col),
            (row + 1, col),
            (row, col - 1),
            (row, col + 1),
        ):
            neighbor = (next_row, next_col)
            if neighbor in coord_set and neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)

    return len(visited) == len(coord_set)


def _validate_grid(grid: Sequence[int]) -> tuple[list[str], bool]:
    """Validate grid dimensions, cell value bounds, and classic house uniqueness.

    Args:
        grid: Row-major sequence of cell values from a ``SudokuPuzzle``.

    Returns:
        A ``(errors, values_valid)`` pair where ``values_valid`` indicates
        whether the grid has length 81 with every entry a non-bool int in ``0..9``.
    """
    errors: list[str] = []
    if len(grid) != CELL_COUNT:
        errors.append(f"Grid must contain exactly {CELL_COUNT} cells, got {len(grid)}.")

    all_values_valid = True
    for idx, value in enumerate(grid):
        if isinstance(value, bool) or not isinstance(value, int):
            all_values_valid = False
            errors.append(f"Grid cell at index {idx} must be an integer in 0..9, got {value!r}.")
        elif not (0 <= value <= BOARD_SIZE):
            all_values_valid = False
            errors.append(f"Grid cell at index {idx} must be in 0..9, got {value}.")

    if len(grid) != CELL_COUNT or not all_values_valid:
        return errors, False

    for row in range(BOARD_SIZE):
        seen_digits: set[int] = set()
        reported_digits: set[int] = set()
        for col in range(BOARD_SIZE):
            digit = grid[row * BOARD_SIZE + col]
            if digit == 0:
                continue
            if digit in seen_digits and digit not in reported_digits:
                errors.append(f"Duplicate digit {digit} in row {row + 1}.")
                reported_digits.add(digit)
            seen_digits.add(digit)

    for col in range(BOARD_SIZE):
        seen_digits = set()
        reported_digits = set()
        for row in range(BOARD_SIZE):
            digit = grid[row * BOARD_SIZE + col]
            if digit == 0:
                continue
            if digit in seen_digits and digit not in reported_digits:
                errors.append(f"Duplicate digit {digit} in column {col + 1}.")
                reported_digits.add(digit)
            seen_digits.add(digit)

    for box in range(BOARD_SIZE):
        seen_digits = set()
        reported_digits = set()
        box_row = (box // BOX_SIZE) * BOX_SIZE
        box_col = (box % BOX_SIZE) * BOX_SIZE
        for dr in range(BOX_SIZE):
            for dc in range(BOX_SIZE):
                digit = grid[(box_row + dr) * BOARD_SIZE + (box_col + dc)]
                if digit == 0:
                    continue
                if digit in seen_digits and digit not in reported_digits:
                    errors.append(f"Duplicate digit {digit} in box {box + 1}.")
                    reported_digits.add(digit)
                seen_digits.add(digit)

    return errors, True


def _validate_killer_cages(puzzle: SudokuPuzzle, *, grid_values_valid: bool) -> list[str]:
    """Validate Killer Sudoku cage geometry, coverage, sums, and cage givens.

    Args:
        puzzle: Killer Sudoku puzzle instance to inspect.
        grid_values_valid: Whether ``puzzle.grid`` has 81 valid ``0..9`` ints.

    Returns:
        List of human-readable validation error messages (empty when valid).
    """
    errors: list[str] = []
    if not puzzle.cages:
        errors.append("Killer Sudoku puzzles must define at least one cage.")
        return errors

    seen_cells: dict[CellCoord, int] = {}
    total_cage_sum = 0
    all_target_sums_int = True

    for cage_idx, cage in enumerate(puzzle.cages):
        size = len(cage.cells)
        size_valid = 1 <= size <= BOARD_SIZE
        if not size_valid:
            errors.append(
                f"Cage {cage_idx} must contain between 1 and {BOARD_SIZE} cells, got {size}."
            )

        unique_cells = set(cage.cells)
        has_duplicate_cells = len(unique_cells) != size
        if has_duplicate_cells:
            seen_in_cage: set[CellCoord] = set()
            duplicates: list[CellCoord] = []
            for cell in cage.cells:
                if cell in seen_in_cage and cell not in duplicates:
                    duplicates.append(cell)
                seen_in_cage.add(cell)
            dup_labels = ", ".join(cell.label for cell in sorted(duplicates))
            errors.append(f"Cage {cage_idx} contains duplicate cell(s): {dup_labels}.")

        if size >= 1 and not are_cells_contiguous(cage.cells):
            errors.append(f"Cage {cage_idx} cells are not orthogonally contiguous.")

        target_sum_is_int = isinstance(cage.target_sum, int) and not isinstance(
            cage.target_sum, bool
        )
        sum_in_range = False
        if not target_sum_is_int:
            all_target_sums_int = False
            errors.append(
                f"Cage {cage_idx} target_sum must be an integer, got {cage.target_sum!r}."
            )
        else:
            total_cage_sum += cage.target_sum
            if size_valid:
                min_sum = MIN_CAGE_SUM[size]
                max_sum = MAX_CAGE_SUM[size]
                if min_sum <= cage.target_sum <= max_sum:
                    sum_in_range = True
                else:
                    errors.append(
                        f"Cage {cage_idx} target sum {cage.target_sum} is out of valid range "
                        f"[{min_sum}, {max_sum}] for size {size}."
                    )

        for cell in sorted(unique_cells):
            if cell in seen_cells:
                errors.append(
                    f"Cell {cell.label} overlaps between cage {seen_cells[cell]} and "
                    f"cage {cage_idx}."
                )
            else:
                seen_cells[cell] = cage_idx

        if grid_values_valid and size_valid and not has_duplicate_cells and target_sum_is_int:
            placed_digits = [
                puzzle.grid[cell.index] for cell in cage.cells if puzzle.grid[cell.index] != 0
            ]
            if placed_digits:
                seen_givens: set[int] = set()
                duplicate_givens: list[int] = []
                for digit in placed_digits:
                    if digit in seen_givens and digit not in duplicate_givens:
                        duplicate_givens.append(digit)
                    seen_givens.add(digit)

                for digit in sorted(duplicate_givens):
                    errors.append(f"Cage {cage_idx} contains duplicate given digit {digit}.")

                placed_sum = sum(placed_digits)
                if placed_sum > cage.target_sum:
                    errors.append(
                        f"Cage {cage_idx} given digits sum to {placed_sum}, exceeding target sum "
                        f"{cage.target_sum}."
                    )
                elif len(placed_digits) == size:
                    if placed_sum != cage.target_sum:
                        errors.append(
                            f"Cage {cage_idx} is fully filled with sum {placed_sum}, expected "
                            f"target sum {cage.target_sum}."
                        )
                elif not duplicate_givens and sum_in_range:
                    required_mask = digits_to_mask(placed_digits)
                    feasible = get_cage_combination_masks(
                        size,
                        cage.target_sum,
                        required_mask=required_mask,
                    )
                    if not feasible:
                        sorted_givens = tuple(sorted(placed_digits))
                        errors.append(
                            f"Cage {cage_idx} placed givens {sorted_givens} have no valid "
                            f"combination for size {size} and target sum {cage.target_sum}."
                        )

    if puzzle.require_full_cage_coverage:
        missing_count = CELL_COUNT - len(seen_cells)
        if missing_count > 0:
            errors.append(
                f"Full-coverage Killer puzzle must cover all {CELL_COUNT} cells; "
                f"{missing_count} cell(s) uncovered."
            )
        if all_target_sums_int and total_cage_sum != FULL_BOARD_SUM:
            errors.append(
                f"Full-coverage Killer puzzle cage sums total {total_cage_sum}, "
                f"expected {FULL_BOARD_SUM}."
            )

    return errors


def validate_puzzle(puzzle: SudokuPuzzle) -> tuple[str, ...]:
    """Validate structural and arithmetic invariants of a Classic or Killer puzzle.

    Args:
        puzzle: Immutable ``SudokuPuzzle`` instance to validate.

    Returns:
        Immutable tuple of validation error messages (empty tuple when valid).
    """
    errors, grid_values_valid = _validate_grid(puzzle.grid)

    if not isinstance(puzzle.variant, PuzzleVariant):
        errors.append(f"Unsupported puzzle variant: {puzzle.variant!r}.")
    elif puzzle.variant is PuzzleVariant.CLASSIC:
        if puzzle.cages:
            errors.append("Classic Sudoku puzzles must not define Killer cages.")
    else:
        errors.extend(_validate_killer_cages(puzzle, grid_values_valid=grid_values_valid))

    valid_modifiers: list[VariantModifier] = []
    for modifier in puzzle.modifiers:
        if isinstance(modifier, VariantModifier):
            valid_modifiers.append(modifier)
        else:
            errors.append(f"Unsupported variant modifier: {modifier!r}.")

    if grid_values_valid and valid_modifiers:
        errors.extend(validate_modifier_givens(puzzle.grid, valid_modifiers))

    logger.debug(
        "Completed puzzle validation",
        extra={
            "event": "puzzle_validation",
            "variant": str(puzzle.variant),
            "modifiers": sorted(modifier.value for modifier in valid_modifiers),
            "cage_count": len(puzzle.cages),
            "error_count": len(errors),
        },
    )
    return tuple(errors)


def assert_valid_puzzle(puzzle: SudokuPuzzle) -> None:
    """Validate ``puzzle`` and raise ``PuzzleValidationError`` if any rule fails.

    Args:
        puzzle: Immutable ``SudokuPuzzle`` instance to validate.

    Raises:
        PuzzleValidationError: If ``validate_puzzle(puzzle)`` returns one or more errors.
    """
    errors = validate_puzzle(puzzle)
    if errors:
        raise PuzzleValidationError(errors)


def canonical_puzzle_hash(puzzle: SudokuPuzzle) -> str:
    """Compute a deterministic SHA-256 hex digest for a Classic or Killer puzzle.

    Cages are normalized by sorting cells within each cage and then sorting cages
    by their ``top_left`` cell coordinate so equivalent puzzles hash identically
    regardless of input cage order or cell order within cages. Active variant
    modifiers are included in sorted order when non-empty.

    Args:
        puzzle: Puzzle instance to fingerprint.

    Returns:
        64-character lowercase hexadecimal SHA-256 digest.
    """
    normalized_cages = sorted(
        (cage.normalized() for cage in puzzle.cages),
        key=lambda cage: (cage.cells, cage.target_sum),
    )
    variant_value = (
        puzzle.variant.value if isinstance(puzzle.variant, PuzzleVariant) else str(puzzle.variant)
    )
    payload: dict[str, object] = {
        "variant": variant_value,
        "grid": list(puzzle.grid),
        "cages": [
            {
                "cells": [[cell.row, cell.col] for cell in cage.cells],
                "target_sum": cage.target_sum,
            }
            for cage in normalized_cages
        ],
    }
    if puzzle.modifiers:
        payload["modifiers"] = sorted(
            modifier.value if isinstance(modifier, VariantModifier) else str(modifier)
            for modifier in puzzle.modifiers
        )
    canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
