"""Unit tests for deterministic Classic and Killer Sudoku difficulty grading."""

from __future__ import annotations

import logging

import pytest

from sudoku_engine import grading as grading_module
from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    PuzzleValidationError,
    SolverTimeoutError,
    UnsolvablePuzzleError,
)
from sudoku_engine.grading import TECHNIQUE_WEIGHTS, grade_puzzle
from sudoku_engine.logical_solver import LogicalSolveResult
from sudoku_engine.models import (
    CELL_COUNT,
    CellCoord,
    DifficultyTier,
    KillerCage,
    PuzzleVariant,
    SolveResult,
    SolverTelemetry,
    SolveStatus,
    SudokuPuzzle,
    TechniqueName,
)

CLASSIC_EASY = "530070000600195000098000060800060003400803001700020006060000280000419005000080079"

CLASSIC_MEDIUM = "000000680000073009309000045490000000803050902000000036960000308700680000028000000"

CLASSIC_HARD = "009000000080605020501078000000000700706040102004000000000720903090301080000000600"

CLASSIC_EXPERT_XWING = (
    "100000569492056108056109240009640801064010000218035604040500016905061402621000005"
)

CLASSIC_DIABOLICAL = (
    "800000000003600000070090200050007000000045700000100030001000068008500010090000400"
)

WIKIPEDIA_KILLER_SOLUTION = tuple(
    int(ch)
    for ch in ("215647398368952174794381652586274931142593867973816425821739546659428713437165289")
)

WIKIPEDIA_KILLER_LAYOUT: tuple[tuple[tuple[int, int], ...], ...] = (
    ((0, 0), (0, 1)),
    ((0, 2), (0, 3), (0, 4)),
    ((0, 5), (1, 4), (1, 5), (2, 4)),
    ((0, 6), (1, 6)),
    ((0, 7), (1, 7)),
    ((0, 8), (1, 8), (2, 8), (3, 8)),
    ((1, 0), (1, 1), (2, 0), (2, 1)),
    ((1, 2), (1, 3)),
    ((2, 2), (2, 3), (3, 3)),
    ((2, 5), (3, 5), (4, 5)),
    ((2, 6), (2, 7), (3, 6)),
    ((3, 0), (4, 0)),
    ((3, 1), (3, 2)),
    ((3, 4), (4, 4), (5, 4)),
    ((3, 7), (4, 6), (4, 7)),
    ((4, 1), (4, 2), (5, 1)),
    ((4, 3), (5, 3), (6, 3)),
    ((4, 8), (5, 8)),
    ((5, 0), (6, 0), (7, 0), (8, 0)),
    ((5, 2), (6, 1), (6, 2)),
    ((5, 5), (6, 5), (6, 6)),
    ((5, 6), (5, 7)),
    ((6, 4), (7, 3), (7, 4), (8, 3)),
    ((6, 7), (6, 8), (7, 7), (7, 8)),
    ((7, 1), (7, 2)),
    ((7, 5), (7, 6)),
    ((8, 1), (8, 2)),
    ((8, 4), (8, 5), (8, 6)),
    ((8, 7), (8, 8)),
)


def _make_wikipedia_killer() -> SudokuPuzzle:
    """Build the full-coverage 0-given Wikipedia Killer Sudoku puzzle."""
    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row, col) for row, col in coords),
            target_sum=sum(WIKIPEDIA_KILLER_SOLUTION[row * 9 + col] for row, col in coords),
        )
        for coords in WIKIPEDIA_KILLER_LAYOUT
    )
    return SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=cages)


def _make_easy_killer() -> SudokuPuzzle:
    """Build a full-coverage 0-given Easy Killer puzzle with single-cell cages."""
    groups: list[tuple[tuple[int, int], ...]] = []
    for idx, coords in enumerate(WIKIPEDIA_KILLER_LAYOUT):
        if idx % 2 == 0:
            for coord in coords:
                groups.append((coord,))
        else:
            groups.append(coords)
    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row, col) for row, col in coords),
            target_sum=sum(WIKIPEDIA_KILLER_SOLUTION[row * 9 + col] for row, col in coords),
        )
        for coords in groups
    )
    return SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=cages)


def test_technique_weights_complete_and_monotonic() -> None:
    """Verify TECHNIQUE_WEIGHTS covers all TechniqueName members monotonically."""
    all_techniques = list(TechniqueName)
    assert set(TECHNIQUE_WEIGHTS.keys()) == set(all_techniques)

    weights_in_order = [TECHNIQUE_WEIGHTS[tech] for tech in all_techniques]
    assert all(weight > 0 for weight in weights_in_order)
    assert weights_in_order == sorted(weights_in_order)

    # Verify strict tier-to-tier progression across complexity bands.
    assert (
        TECHNIQUE_WEIGHTS[TechniqueName.HIDDEN_SINGLE]
        < TECHNIQUE_WEIGHTS[TechniqueName.UNIQUE_CAGE_COMBINATION]
        < TECHNIQUE_WEIGHTS[TechniqueName.POINTING_PAIR]
        < TECHNIQUE_WEIGHTS[TechniqueName.NAKED_PAIR]
        < TECHNIQUE_WEIGHTS[TechniqueName.HIDDEN_TRIPLE]
        < TECHNIQUE_WEIGHTS[TechniqueName.CAGE_SPLITTING]
        < TECHNIQUE_WEIGHTS[TechniqueName.X_WING]
        < TECHNIQUE_WEIGHTS[TechniqueName.FALLBACK_SEARCH]
    )


def test_classic_grading_tier_classification_and_monotonicity() -> None:
    """Verify Classic Easy -> Medium -> Hard -> Expert -> Diabolical grading order."""
    easy_report = grade_puzzle(SudokuPuzzle.from_string(CLASSIC_EASY))
    medium_report = grade_puzzle(SudokuPuzzle.from_string(CLASSIC_MEDIUM))
    hard_report = grade_puzzle(SudokuPuzzle.from_string(CLASSIC_HARD))
    expert_report = grade_puzzle(SudokuPuzzle.from_string(CLASSIC_EXPERT_XWING))
    diabolical_report = grade_puzzle(SudokuPuzzle.from_string(CLASSIC_DIABOLICAL))

    assert easy_report.tier is DifficultyTier.EASY
    assert medium_report.tier is DifficultyTier.MEDIUM
    assert hard_report.tier is DifficultyTier.HARD
    assert expert_report.tier is DifficultyTier.EXPERT
    assert diabolical_report.tier is DifficultyTier.DIABOLICAL

    assert not easy_report.required_backtracking
    assert not medium_report.required_backtracking
    assert not hard_report.required_backtracking
    assert not expert_report.required_backtracking
    assert diabolical_report.required_backtracking

    assert (
        easy_report.score
        < medium_report.score
        < hard_report.score
        < expert_report.score
        < diabolical_report.score
    )
    assert TechniqueName.X_WING in expert_report.technique_counts
    assert TechniqueName.FALLBACK_SEARCH in diabolical_report.technique_counts
    assert all(
        report.elapsed_ms >= 0.0
        for report in (
            easy_report,
            medium_report,
            hard_report,
            expert_report,
            diabolical_report,
        )
    )


def test_killer_grading_classification_and_monotonicity() -> None:
    """Verify Killer Sudoku puzzles grade cleanly and monotonically by complexity."""
    easy_killer_report = grade_puzzle(_make_easy_killer())
    wiki_killer_report = grade_puzzle(_make_wikipedia_killer())

    assert easy_killer_report.tier is DifficultyTier.EASY
    assert wiki_killer_report.tier is DifficultyTier.MEDIUM
    assert not easy_killer_report.required_backtracking
    assert not wiki_killer_report.required_backtracking
    assert easy_killer_report.score < wiki_killer_report.score
    assert TechniqueName.SINGLE_CELL_CAGE in easy_killer_report.technique_counts
    assert TechniqueName.RULE_OF_45 in wiki_killer_report.technique_counts


def test_grading_is_deterministic_and_handles_already_solved_board() -> None:
    """Verify repeated grading yields identical results and solved boards grade as EASY/0."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_MEDIUM)
    first = grade_puzzle(puzzle)
    second = grade_puzzle(puzzle)
    assert first.tier is second.tier
    assert first.score == second.score
    assert first.technique_counts == second.technique_counts
    assert first.required_backtracking is second.required_backtracking

    solved = SudokuPuzzle(grid=WIKIPEDIA_KILLER_SOLUTION, variant=PuzzleVariant.CLASSIC)
    solved_report = grade_puzzle(solved)
    assert solved_report.tier is DifficultyTier.EASY
    assert solved_report.score == 0
    assert solved_report.technique_counts == {}
    assert not solved_report.required_backtracking


def test_grade_puzzle_raises_for_invalid_unsolvable_and_non_unique() -> None:
    """Verify grade_puzzle raises exact domain errors for invalid/unsolvable/non-unique boards."""
    # Invalid puzzle (duplicate digit 1 in row 1).
    invalid_grid = [0] * CELL_COUNT
    invalid_grid[0] = 1
    invalid_grid[1] = 1
    with pytest.raises(PuzzleValidationError):
        grade_puzzle(SudokuPuzzle(grid=tuple(invalid_grid), variant=PuzzleVariant.CLASSIC))

    # Structurally valid but unsolvable Classic puzzle (R1C1 has zero candidates).
    unsolvable_grid = [0] * CELL_COUNT
    for col, digit in ((1, 1), (2, 2), (3, 3), (4, 4), (5, 5)):
        unsolvable_grid[col] = digit
    for row, digit in ((1, 6), (2, 7), (3, 8), (4, 9)):
        unsolvable_grid[row * 9] = digit
    with pytest.raises(UnsolvablePuzzleError):
        grade_puzzle(SudokuPuzzle(grid=tuple(unsolvable_grid), variant=PuzzleVariant.CLASSIC))

    # Non-unique Classic puzzle (empty board admits many solutions).
    with pytest.raises(NonUniquePuzzleError):
        grade_puzzle(SudokuPuzzle(variant=PuzzleVariant.CLASSIC))

    # Non-unique Killer puzzle (all 9 rows as 9-cell 45-sum cages admits many solutions).
    row_cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row, col) for col in range(9)),
            target_sum=45,
        )
        for row in range(9)
    )
    with pytest.raises(NonUniquePuzzleError):
        grade_puzzle(SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=row_cages))


def test_grade_puzzle_raises_solver_timeout_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify SolverTimeoutError is raised on both exact-check and logical-phase timeouts."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_EASY)

    # Case 1: uniqueness verification times out.
    def _timeout_exact(
        _puzzle: SudokuPuzzle,
        *,
        max_solutions: int = 2,
        timeout_seconds: float = 5.0,
    ) -> SolveResult:
        _ = (max_solutions, timeout_seconds)
        return SolveResult(
            status=SolveStatus.TIMEOUT,
            solutions=(),
            telemetry=SolverTelemetry(
                elapsed_ms=1.0,
                nodes_explored=10,
                backtracks=5,
                propagation_steps=20,
            ),
        )

    monkeypatch.setattr(grading_module, "solve_puzzle", _timeout_exact)
    with pytest.raises(SolverTimeoutError, match="Uniqueness verification"):
        grade_puzzle(puzzle, timeout_seconds=0.01)

    # Case 2: exact uniqueness succeeds, then logical solve exceeds remaining budget.
    def _unique_exact(
        _puzzle: SudokuPuzzle,
        *,
        max_solutions: int = 2,
        timeout_seconds: float = 5.0,
    ) -> SolveResult:
        _ = (max_solutions, timeout_seconds)
        return SolveResult(
            status=SolveStatus.SOLVED_UNIQUE,
            solutions=(WIKIPEDIA_KILLER_SOLUTION,),
            telemetry=SolverTelemetry(
                elapsed_ms=0.5,
                nodes_explored=1,
                backtracks=0,
                propagation_steps=50,
            ),
        )

    def _incomplete_logical(
        _puzzle: SudokuPuzzle,
        *,
        allow_fallback: bool = True,
        timeout_seconds: float = 5.0,
    ) -> LogicalSolveResult:
        _ = (allow_fallback, timeout_seconds)
        return LogicalSolveResult(
            solved=False,
            final_grid=puzzle.grid,
            steps=(),
            used_backtracking=False,
            elapsed_ms=10.0,
        )

    monkeypatch.setattr(grading_module, "solve_puzzle", _unique_exact)
    monkeypatch.setattr(grading_module, "solve_logically", _incomplete_logical)
    with pytest.raises(SolverTimeoutError, match="Logical grading"):
        grade_puzzle(puzzle, timeout_seconds=0.01)


def test_grade_puzzle_logs_summary(caplog: pytest.LogCaptureFixture) -> None:
    """Verify grade_puzzle emits an INFO summary log via logging.getLogger(__name__)."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_EASY)
    with caplog.at_level(logging.INFO, logger="sudoku_engine.grading"):
        report = grade_puzzle(puzzle)

    assert any(
        "Graded classic puzzle" in record.getMessage()
        and report.tier.value in record.getMessage()
        and f"score={report.score}" in record.getMessage()
        for record in caplog.records
    )
