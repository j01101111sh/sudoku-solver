"""Performance and correctness regression benchmark suite for ``sudoku_engine``.

Exercises all curated Classic and Killer Sudoku fixtures to verify 100%
solution accuracy, uniqueness detection, deterministic search-tree behavior,
generous CI-safe latency guards, and Rule-of-45 node reduction on
``KILLER_HARD_ZERO_GIVENS``.
"""

from __future__ import annotations

import pytest

from sudoku_engine import (
    SolveStatus,
    SudokuPuzzle,
    is_valid_solution,
    solve_puzzle,
)
from tests.sudoku_engine.fixtures import (
    CLASSIC_17_CLUE,
    CLASSIC_17_CLUE_SOLUTION,
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    CLASSIC_HARD,
    CLASSIC_HARD_SOLUTION,
    CLASSIC_INKALA,
    CLASSIC_INKALA_SOLUTION,
    CLASSIC_MEDIUM,
    CLASSIC_MEDIUM_SOLUTION,
    CLASSIC_MULTI_SOLUTION,
    CLASSIC_UNSOLVABLE,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
    KILLER_HARD_ZERO_GIVENS,
    KILLER_HARD_ZERO_GIVENS_SOLUTION,
    KILLER_MULTI_SOLUTION,
    KILLER_PARTIAL_GIVENS,
    KILLER_PARTIAL_GIVENS_SOLUTION,
    KILLER_UNSOLVABLE,
    UNIQUE_CLASSIC_FIXTURES,
    UNIQUE_KILLER_FIXTURES,
)

CLASSIC_BENCHMARK_CASES: tuple[tuple[str, SudokuPuzzle, tuple[int, ...], float], ...] = (
    ("classic_easy", CLASSIC_EASY, CLASSIC_EASY_SOLUTION, 100.0),
    ("classic_medium", CLASSIC_MEDIUM, CLASSIC_MEDIUM_SOLUTION, 100.0),
    ("classic_hard", CLASSIC_HARD, CLASSIC_HARD_SOLUTION, 250.0),
    ("classic_17_clue", CLASSIC_17_CLUE, CLASSIC_17_CLUE_SOLUTION, 200.0),
    ("classic_inkala", CLASSIC_INKALA, CLASSIC_INKALA_SOLUTION, 500.0),
)

KILLER_BENCHMARK_CASES: tuple[tuple[str, SudokuPuzzle, tuple[int, ...], float], ...] = (
    ("killer_easy_zero_givens", KILLER_EASY_ZERO_GIVENS, KILLER_EASY_ZERO_GIVENS_SOLUTION, 250.0),
    ("killer_hard_zero_givens", KILLER_HARD_ZERO_GIVENS, KILLER_HARD_ZERO_GIVENS_SOLUTION, 500.0),
    ("killer_partial_givens", KILLER_PARTIAL_GIVENS, KILLER_PARTIAL_GIVENS_SOLUTION, 250.0),
)


@pytest.mark.parametrize(
    ("name", "puzzle", "expected_solution", "max_latency_ms"),
    CLASSIC_BENCHMARK_CASES,
)
def test_classic_solver_benchmark_correctness_uniqueness_and_latency(
    name: str,
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
    max_latency_ms: float,
) -> None:
    """Verify accuracy, uniqueness, and latency budget for every Classic fixture."""
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)

    assert result.status is SolveStatus.SOLVED_UNIQUE, f"{name} failed with {result.status}"
    assert result.is_unique is True, f"{name} was not uniquely solved"
    assert result.solution == expected_solution, f"{name} did not match ground truth"
    assert is_valid_solution(puzzle, result.solution), f"{name} failed solution verification"
    assert result.telemetry.elapsed_ms < max_latency_ms, (
        f"{name} took {result.telemetry.elapsed_ms:.2f}ms (budget {max_latency_ms:.1f}ms)"
    )


@pytest.mark.parametrize(
    ("name", "puzzle", "expected_solution", "max_latency_ms"),
    KILLER_BENCHMARK_CASES,
)
def test_killer_solver_benchmark_correctness_uniqueness_and_latency(
    name: str,
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
    max_latency_ms: float,
) -> None:
    """Verify accuracy, uniqueness, and latency budget for every Killer fixture."""
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)

    assert result.status is SolveStatus.SOLVED_UNIQUE, f"{name} failed with {result.status}"
    assert result.is_unique is True, f"{name} was not uniquely solved"
    assert result.solution == expected_solution, f"{name} did not match ground truth"
    assert is_valid_solution(puzzle, result.solution), f"{name} failed solution verification"
    assert result.telemetry.elapsed_ms < max_latency_ms, (
        f"{name} took {result.telemetry.elapsed_ms:.2f}ms (budget {max_latency_ms:.1f}ms)"
    )


def test_full_curated_benchmark_suite_100_percent_accuracy_and_total_budget() -> None:
    """Verify 100% accuracy across all curated Classic and Killer fixtures within budget."""
    all_fixtures = UNIQUE_CLASSIC_FIXTURES + UNIQUE_KILLER_FIXTURES
    total_elapsed_ms = 0.0
    verified_count = 0

    for name, puzzle, expected_solution in all_fixtures:
        result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)
        assert result.is_unique is True, f"{name} was not uniquely solved"
        assert result.solution == expected_solution, f"{name} mismatch against ground truth"
        assert is_valid_solution(puzzle, result.solution), f"{name} failed solution validator"
        total_elapsed_ms += result.telemetry.elapsed_ms
        verified_count += 1

    assert verified_count == len(all_fixtures)
    assert total_elapsed_ms < 1500.0, (
        f"Aggregate suite latency regressed to {total_elapsed_ms:.2f}ms (budget 1500.0ms)"
    )


def test_rule_of_45_node_reduction_on_killer_hard_zero_givens() -> None:
    """Verify Rule-of-45 virtual cages dramatically reduce search nodes on Killer Hard."""
    with_r45 = solve_puzzle(
        KILLER_HARD_ZERO_GIVENS,
        max_solutions=2,
        timeout_seconds=5.0,
        use_rule_of_45=True,
    )
    without_r45 = solve_puzzle(
        KILLER_HARD_ZERO_GIVENS,
        max_solutions=2,
        timeout_seconds=5.0,
        use_rule_of_45=False,
    )

    assert with_r45.status is SolveStatus.SOLVED_UNIQUE
    assert with_r45.is_unique is True
    assert with_r45.solution == KILLER_HARD_ZERO_GIVENS_SOLUTION
    assert is_valid_solution(KILLER_HARD_ZERO_GIVENS, with_r45.solution)

    assert without_r45.status is SolveStatus.SOLVED_UNIQUE
    assert without_r45.is_unique is True
    assert without_r45.solution == KILLER_HARD_ZERO_GIVENS_SOLUTION
    assert is_valid_solution(KILLER_HARD_ZERO_GIVENS, without_r45.solution)

    assert with_r45.telemetry.nodes_explored < without_r45.telemetry.nodes_explored
    assert without_r45.telemetry.nodes_explored >= 10 * with_r45.telemetry.nodes_explored, (
        "Expected >=10x node reduction from Rule-of-45 on KILLER_HARD_ZERO_GIVENS: "
        f"with={with_r45.telemetry.nodes_explored}, without={without_r45.telemetry.nodes_explored}"
    )
    assert with_r45.telemetry.backtracks < without_r45.telemetry.backtracks
    assert with_r45.telemetry.elapsed_ms < 500.0


@pytest.mark.parametrize(
    ("name", "puzzle", "expected_status", "max_latency_ms"),
    [
        ("classic_multi_solution", CLASSIC_MULTI_SOLUTION, SolveStatus.SOLVED_MULTIPLE, 250.0),
        ("classic_unsolvable", CLASSIC_UNSOLVABLE, SolveStatus.UNSOLVABLE, 250.0),
        ("killer_multi_solution", KILLER_MULTI_SOLUTION, SolveStatus.SOLVED_MULTIPLE, 250.0),
        ("killer_unsolvable", KILLER_UNSOLVABLE, SolveStatus.UNSOLVABLE, 250.0),
    ],
)
def test_non_unique_and_unsolvable_benchmark_termination(
    name: str,
    puzzle: SudokuPuzzle,
    expected_status: SolveStatus,
    max_latency_ms: float,
) -> None:
    """Verify multi-solution and unsolvable fixtures classify accurately and quickly."""
    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)
    assert result.status is expected_status, f"{name} returned {result.status}"
    assert result.telemetry.elapsed_ms < max_latency_ms, (
        f"{name} took {result.telemetry.elapsed_ms:.2f}ms (budget {max_latency_ms:.1f}ms)"
    )


def test_solver_search_tree_determinism_regression() -> None:
    """Verify repeated solves produce identical solutions and search-tree counters."""
    for puzzle in (CLASSIC_INKALA, KILLER_HARD_ZERO_GIVENS):
        first = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)
        second = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)
        assert first.solution == second.solution
        assert first.telemetry.nodes_explored == second.telemetry.nodes_explored
        assert first.telemetry.backtracks == second.telemetry.backtracks
        assert first.telemetry.propagation_steps == second.telemetry.propagation_steps
