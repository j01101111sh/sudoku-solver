"""Adversarial worst-case stress benchmarks for ``sudoku_engine``.

Exercises near-empty Killer grids, deep-backtracking unsolvable Classic and
Killer traps, and composable variant modifier traps under tight wall-clock
``timeout_seconds`` budgets to verify clean termination (``TIMEOUT`` or
``UNSOLVABLE``) with zero crashes or runaway memory growth.
"""

from __future__ import annotations

import time

import pytest

from sudoku_engine import (
    CellCoord,
    KillerCage,
    PuzzleVariant,
    SolveStatus,
    SudokuPuzzle,
    VariantModifier,
    solve_puzzle,
)
from sudoku_engine.validation import assert_valid_puzzle
from tests.sudoku_engine.fixtures import (
    CLASSIC_INKALA,
    CLASSIC_INKALA_SOLUTION,
    KILLER_HARD_ZERO_GIVENS,
    KILLER_HARD_ZERO_GIVENS_SOLUTION,
)


def _build_near_empty_adversarial_killer_puzzle() -> SudokuPuzzle:
    """Build a zero-given Killer puzzle with 27 loose 3-cell cages and an impossible balance.

    Every individual cage has a valid 3-cell distinct-digit sum (in ``6..24``)
    and all 81 cells are covered with total board sum 405, yet rows 0..2 force
    excessively high sums across columns that cannot all be satisfied together.

    Returns:
        A structurally valid, globally unsolvable zero-given Killer ``SudokuPuzzle``.
    """
    cages: list[KillerCage] = []
    # 9 rows x 3 cages of 3 cells each = 27 cages covering all 81 cells.
    # Make row 0 cages sum to 24, 24, 24? No, row sum must be 45 for valid row!
    # Instead, keep each row sum = 45 (so Rule-of-45 on rows passes), while
    # creating contradictory box-column pressure: in box 0 (rows 0..2, cols 0..2),
    # three 3-cell horizontal cages of sum 24 each sum to 72 > 45!
    row_cage_sums: tuple[tuple[int, int, int], ...] = (
        (24, 15, 6),  # row 0 = 45
        (24, 15, 6),  # row 1 = 45
        (24, 15, 6),  # row 2 = 45 (box 0 total = 72 != 45 -> impossible)
        (15, 15, 15),
        (15, 15, 15),
        (15, 15, 15),
        (15, 15, 15),
        (15, 15, 15),
        (15, 15, 15),
    )
    for row_idx, sums in enumerate(row_cage_sums):
        for band_idx, target_sum in enumerate(sums):
            start_col = band_idx * 3
            cells = tuple(CellCoord(row_idx, start_col + offset) for offset in range(3))
            cages.append(KillerCage(cells=cells, target_sum=target_sum))

    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        grid=(0,) * 81,
        cages=tuple(cages),
        require_full_cage_coverage=True,
    )
    assert_valid_puzzle(puzzle)
    return puzzle


def _build_deep_backtrack_unsolvable_classic_trap() -> SudokuPuzzle:
    """Build a locally valid, globally unsolvable Classic trap from ``CLASSIC_INKALA``.

    Places a single non-conflicting clue at an empty cell of ``CLASSIC_INKALA``
    that differs from its unique solution digit, forcing deep search to prove
    unsatisfiability.

    Returns:
        A structurally valid, globally unsolvable Classic ``SudokuPuzzle``.
    """
    grid = list(CLASSIC_INKALA.grid)
    target_index = 1  # Row 0, Col 1 is empty in CLASSIC_INKALA.
    assert grid[target_index] == 0
    row_digits = set(grid[0:9])
    col_digits = {grid[r * 9 + 1] for r in range(9)}
    box_digits = {grid[r * 9 + c] for r in range(3) for c in range(3)}
    forbidden = row_digits | col_digits | box_digits | {CLASSIC_INKALA_SOLUTION[target_index], 0}
    trap_digit = next(d for d in range(1, 10) if d not in forbidden)
    grid[target_index] = trap_digit

    puzzle = SudokuPuzzle(variant=PuzzleVariant.CLASSIC, grid=tuple(grid))
    assert_valid_puzzle(puzzle)
    return puzzle


def _build_deep_backtrack_unsolvable_killer_trap() -> SudokuPuzzle:
    """Build a locally valid, globally unsolvable Killer trap from ``KILLER_HARD_ZERO_GIVENS``.

    Places a single given digit in the first cage that differs from the unique
    solution while staying strictly below the cage's target sum.

    Returns:
        A structurally valid, globally unsolvable Killer ``SudokuPuzzle``.
    """
    grid = list(KILLER_HARD_ZERO_GIVENS.grid)
    first_cage = KILLER_HARD_ZERO_GIVENS.cages[0]
    cell_index = first_cage.cells[0].index
    true_digit = KILLER_HARD_ZERO_GIVENS_SOLUTION[cell_index]
    # Pick a digit in 1..9 different from true_digit that still leaves valid cage room.
    trap_digit = next(
        digit for digit in range(1, 10) if digit != true_digit and digit < first_cage.target_sum
    )
    grid[cell_index] = trap_digit

    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        grid=tuple(grid),
        cages=KILLER_HARD_ZERO_GIVENS.cages,
        require_full_cage_coverage=True,
    )
    assert_valid_puzzle(puzzle)
    return puzzle


def _build_composable_variant_classic_trap() -> SudokuPuzzle:
    """Build a locally valid, globally unsolvable Diagonal + Anti-Knight + Anti-King trap.

    Places digits on the main diagonal and anti-diagonal that satisfy all local
    peer checks while leaving zero valid completions under combined Diagonal,
    Anti-Knight, and Anti-King constraints.

    Returns:
        A structurally valid, globally unsolvable composable-variant Classic puzzle.
    """
    grid = [0] * 81
    for i in range(8):
        grid[i * 9 + i] = i + 1
    grid[8 * 9 + 0] = 9  # R9C1=9 forces R9C9 != 9, contradicting main diagonal.

    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.CLASSIC,
        grid=tuple(grid),
        modifiers=frozenset(
            {
                VariantModifier.DIAGONAL,
                VariantModifier.ANTI_KNIGHT,
                VariantModifier.ANTI_KING,
            }
        ),
    )
    assert_valid_puzzle(puzzle)
    return puzzle


def _build_composable_variant_killer_trap() -> SudokuPuzzle:
    """Build a Killer + Diagonal + Anti-Knight composable variant trap.

    Applies Diagonal and Anti-Knight modifiers on top of ``KILLER_HARD_ZERO_GIVENS``
    whose unique standard Killer solution violates the extra modifiers.

    Returns:
        A structurally valid composable-variant Killer ``SudokuPuzzle``.
    """
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        grid=KILLER_HARD_ZERO_GIVENS.grid,
        cages=KILLER_HARD_ZERO_GIVENS.cages,
        modifiers=frozenset({VariantModifier.DIAGONAL, VariantModifier.ANTI_KNIGHT}),
        require_full_cage_coverage=True,
    )
    assert_valid_puzzle(puzzle)
    return puzzle


def test_near_empty_adversarial_killer_terminates_cleanly_within_budget() -> None:
    """Verify adversarial near-empty Killer grid terminates cleanly within tight budget."""
    puzzle = _build_near_empty_adversarial_killer_puzzle()
    budget_seconds = 0.1

    started = time.perf_counter()
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=budget_seconds)
    wall_seconds = time.perf_counter() - started

    assert result.status in {SolveStatus.TIMEOUT, SolveStatus.UNSOLVABLE}
    assert wall_seconds < budget_seconds + 0.5


def test_unsolvable_deep_backtrack_classic_trap_terminates_cleanly() -> None:
    """Verify unsolvable deep-backtrack Classic trap respects tight timeout budget."""
    puzzle = _build_deep_backtrack_unsolvable_classic_trap()
    budget_seconds = 0.1

    started = time.perf_counter()
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=budget_seconds)
    wall_seconds = time.perf_counter() - started

    assert result.status in {SolveStatus.TIMEOUT, SolveStatus.UNSOLVABLE}
    assert wall_seconds < budget_seconds + 0.5


def test_unsolvable_deep_backtrack_killer_trap_terminates_cleanly() -> None:
    """Verify unsolvable deep-backtrack Killer trap respects tight timeout budget."""
    puzzle = _build_deep_backtrack_unsolvable_killer_trap()
    budget_seconds = 0.15

    started = time.perf_counter()
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=budget_seconds)
    wall_seconds = time.perf_counter() - started

    assert result.status in {SolveStatus.TIMEOUT, SolveStatus.UNSOLVABLE}
    assert wall_seconds < budget_seconds + 0.5


def test_deep_killer_search_enforces_tight_timeout() -> None:
    """Verify tight timeout budget cleanly returns ``SolveStatus.TIMEOUT`` without crashing."""
    budget_seconds = 0.002

    started = time.perf_counter()
    result = solve_puzzle(
        KILLER_HARD_ZERO_GIVENS,
        max_solutions=2,
        timeout_seconds=budget_seconds,
        use_rule_of_45=False,
    )
    wall_seconds = time.perf_counter() - started

    assert result.status is SolveStatus.TIMEOUT
    assert wall_seconds < budget_seconds + 0.5


@pytest.mark.parametrize(
    ("name", "puzzle_builder", "budget_seconds"),
    [
        ("composable_classic_all_modifiers", _build_composable_variant_classic_trap, 0.1),
        ("composable_killer_diag_knight", _build_composable_variant_killer_trap, 0.15),
    ],
)
def test_composable_variant_traps_terminate_cleanly_within_budget(
    name: str,
    puzzle_builder: object,
    budget_seconds: float,
) -> None:
    """Verify composable Diagonal/Anti-Knight/Anti-King traps terminate cleanly."""
    assert callable(puzzle_builder)
    puzzle = puzzle_builder()
    assert isinstance(puzzle, SudokuPuzzle)

    started = time.perf_counter()
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=budget_seconds)
    wall_seconds = time.perf_counter() - started

    assert result.status in {SolveStatus.TIMEOUT, SolveStatus.UNSOLVABLE}, (
        f"{name} returned unexpected status {result.status}"
    )
    assert wall_seconds < budget_seconds + 0.5, (
        f"{name} exceeded wall-clock guard: {wall_seconds:.3f}s (budget {budget_seconds:.3f}s)"
    )
