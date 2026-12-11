"""Unit tests for the unique Classic and Killer Sudoku puzzle generator."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from sudoku_engine import generator as generator_module
from sudoku_engine.exceptions import SolverTimeoutError
from sudoku_engine.generator import (
    GeneratedPuzzle,
    generate_classic_puzzle,
    generate_killer_puzzle,
)
from sudoku_engine.grading import grade_puzzle
from sudoku_engine.models import (
    CELL_COUNT,
    FULL_BOARD_SUM,
    CellCoord,
    DifficultyTier,
    PuzzleVariant,
)
from sudoku_engine.solver import count_solutions, is_valid_solution
from sudoku_engine.validation import are_cells_contiguous, assert_valid_puzzle


def _assert_rotational_symmetry(grid: tuple[int, ...]) -> None:
    """Assert that clue positions in ``grid`` preserve 180-degree rotational symmetry."""
    for idx in range(CELL_COUNT):
        assert (grid[idx] == 0) == (grid[CELL_COUNT - 1 - idx] == 0), (
            f"Asymmetry detected between cell {idx} and {CELL_COUNT - 1 - idx}."
        )


def _assert_valid_generated_classic(
    generated: GeneratedPuzzle,
    *,
    expected_tier: DifficultyTier,
    expect_symmetric: bool,
) -> None:
    """Verify all structural, uniqueness, symmetry, and grading invariants for Classic."""
    assert isinstance(generated, GeneratedPuzzle)
    assert generated.puzzle.variant is PuzzleVariant.CLASSIC
    assert generated.puzzle.cages == ()
    assert_valid_puzzle(generated.puzzle)

    clue_count = sum(1 for value in generated.puzzle.grid if value != 0)
    assert 17 <= clue_count < CELL_COUNT

    if expect_symmetric:
        _assert_rotational_symmetry(generated.puzzle.grid)

    assert is_valid_solution(generated.puzzle, generated.solution)

    exact = count_solutions(generated.puzzle, limit=2, timeout_seconds=5.0)
    assert exact.is_unique
    assert exact.solution == generated.solution

    assert generated.report.tier is expected_tier
    regraded = grade_puzzle(generated.puzzle, timeout_seconds=5.0)
    assert regraded.tier is expected_tier
    assert regraded.score == generated.report.score


def _assert_valid_generated_killer(
    generated: GeneratedPuzzle,
    *,
    expected_tier: DifficultyTier,
    forbid_single_cell_cages: bool,
) -> None:
    """Verify full-coverage geometry, sums, uniqueness, and grading invariants for Killer."""
    assert isinstance(generated, GeneratedPuzzle)
    assert generated.puzzle.variant is PuzzleVariant.KILLER
    assert all(value == 0 for value in generated.puzzle.grid)
    assert_valid_puzzle(generated.puzzle)

    covered: set[CellCoord] = set()
    total_sum = 0
    for cage in generated.puzzle.cages:
        assert are_cells_contiguous(cage.cells)
        if forbid_single_cell_cages:
            assert len(cage.cells) >= 2
        cage_digits = [generated.solution[coord.index] for coord in cage.cells]
        assert len(set(cage_digits)) == len(cage_digits)
        assert sum(cage_digits) == cage.target_sum
        total_sum += cage.target_sum
        for coord in cage.cells:
            assert coord not in covered
            covered.add(coord)

    assert len(covered) == CELL_COUNT
    assert total_sum == FULL_BOARD_SUM

    assert is_valid_solution(generated.puzzle, generated.solution)

    exact = count_solutions(generated.puzzle, limit=2, timeout_seconds=5.0)
    assert exact.is_unique
    assert exact.solution == generated.solution

    assert generated.report.tier is expected_tier
    regraded = grade_puzzle(generated.puzzle, timeout_seconds=5.0)
    assert regraded.tier is expected_tier
    assert regraded.score == generated.report.score


@pytest.mark.parametrize(
    ("difficulty", "seed"),
    [
        (DifficultyTier.EASY, 1),
        (DifficultyTier.MEDIUM, 2),
        (DifficultyTier.HARD, 2),
        (DifficultyTier.EXPERT, 2),
        (DifficultyTier.DIABOLICAL, 1),
    ],
)
def test_generate_classic_puzzle_symmetric_all_tiers(
    difficulty: DifficultyTier,
    seed: int,
) -> None:
    """Verify symmetric Classic generation hits every tier with verified uniqueness."""
    generated = generate_classic_puzzle(
        difficulty,
        symmetric=True,
        seed=seed,
        timeout_seconds=10.0,
    )
    _assert_valid_generated_classic(
        generated,
        expected_tier=difficulty,
        expect_symmetric=True,
    )


def test_generate_classic_puzzle_asymmetric() -> None:
    """Verify asymmetric Classic generation produces valid, unique puzzles at target tier."""
    generated = generate_classic_puzzle(
        DifficultyTier.MEDIUM,
        symmetric=False,
        seed=1,
        timeout_seconds=10.0,
    )
    _assert_valid_generated_classic(
        generated,
        expected_tier=DifficultyTier.MEDIUM,
        expect_symmetric=False,
    )


def test_generate_classic_puzzle_unseeded_system_random_smoke() -> None:
    """Verify unseeded Classic generation uses secrets.SystemRandom() cleanly."""
    generated = generate_classic_puzzle(
        DifficultyTier.EASY,
        symmetric=True,
        seed=None,
        timeout_seconds=10.0,
    )
    _assert_valid_generated_classic(
        generated,
        expected_tier=DifficultyTier.EASY,
        expect_symmetric=True,
    )


@pytest.mark.parametrize(
    ("difficulty", "seed", "forbid_singles"),
    [
        (DifficultyTier.EASY, 1, False),
        (DifficultyTier.MEDIUM, 1, True),
        (DifficultyTier.HARD, 1, True),
        (DifficultyTier.EXPERT, 1, True),
        (DifficultyTier.DIABOLICAL, 1, True),
    ],
)
def test_generate_killer_puzzle_all_tiers(
    difficulty: DifficultyTier,
    seed: int,
    forbid_singles: bool,
) -> None:
    """Verify 0-given full-coverage Killer generation across EASY through DIABOLICAL."""
    generated = generate_killer_puzzle(
        difficulty,
        seed=seed,
        timeout_seconds=15.0,
    )
    _assert_valid_generated_killer(
        generated,
        expected_tier=difficulty,
        forbid_single_cell_cages=forbid_singles,
    )


def test_generate_killer_puzzle_unseeded_system_random_smoke() -> None:
    """Verify unseeded Killer generation uses secrets.SystemRandom() cleanly."""
    generated = generate_killer_puzzle(
        DifficultyTier.MEDIUM,
        seed=None,
        timeout_seconds=15.0,
    )
    _assert_valid_generated_killer(
        generated,
        expected_tier=DifficultyTier.MEDIUM,
        forbid_single_cell_cages=True,
    )


def test_generator_determinism_with_seed() -> None:
    """Verify identical seeds reproduce identical puzzles and distinct seeds diverge."""
    classic_a = generate_classic_puzzle(DifficultyTier.EASY, seed=101)
    classic_b = generate_classic_puzzle(DifficultyTier.EASY, seed=101)
    classic_c = generate_classic_puzzle(DifficultyTier.EASY, seed=202)

    assert classic_a.puzzle == classic_b.puzzle
    assert classic_a.solution == classic_b.solution
    assert classic_a.puzzle.canonical_hash() == classic_b.puzzle.canonical_hash()
    assert classic_a.report.score == classic_b.report.score
    assert classic_a.report.technique_counts == classic_b.report.technique_counts
    assert classic_a.puzzle != classic_c.puzzle

    killer_a = generate_killer_puzzle(DifficultyTier.MEDIUM, seed=303)
    killer_b = generate_killer_puzzle(DifficultyTier.MEDIUM, seed=303)
    killer_c = generate_killer_puzzle(DifficultyTier.MEDIUM, seed=404)

    assert killer_a.puzzle == killer_b.puzzle
    assert killer_a.solution == killer_b.solution
    assert killer_a.puzzle.canonical_hash() == killer_b.puzzle.canonical_hash()
    assert killer_a.report.score == killer_b.report.score
    assert killer_a.report.technique_counts == killer_b.report.technique_counts
    assert killer_a.puzzle != killer_c.puzzle


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"max_attempts": -2},
        {"max_attempts": True},
        {"timeout_seconds": 0.0},
        {"timeout_seconds": -1.5},
        {"timeout_seconds": float("nan")},
        {"timeout_seconds": float("inf")},
        {"timeout_seconds": True},
        {"seed": True},
        {"difficulty": "easy"},
    ],
)
def test_generators_reject_invalid_arguments(kwargs: dict[str, Any]) -> None:
    """Verify both Classic and Killer generators raise ValueError on invalid inputs."""
    with pytest.raises(ValueError):
        generate_classic_puzzle(**kwargs)
    with pytest.raises(ValueError):
        generate_killer_puzzle(**kwargs)


def test_generators_raise_solver_timeout_error_on_exhausted_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify SolverTimeoutError is raised when time or attempt budgets are exhausted."""
    with pytest.raises(SolverTimeoutError, match="Classic"):
        generate_classic_puzzle(
            DifficultyTier.HARD,
            seed=1,
            max_attempts=1,
            timeout_seconds=1e-9,
        )

    with pytest.raises(SolverTimeoutError, match="Killer"):
        generate_killer_puzzle(
            DifficultyTier.HARD,
            seed=1,
            max_attempts=1,
            timeout_seconds=1e-9,
        )

    def _always_none(*_args: object, **_kwargs: object) -> None:
        """Stub attempt helper returning None to simulate exhausted max_attempts."""
        return None

    monkeypatch.setattr(generator_module, "_attempt_classic_easy", _always_none)
    with pytest.raises(SolverTimeoutError, match="2 attempt"):
        generate_classic_puzzle(DifficultyTier.EASY, seed=1, max_attempts=2, timeout_seconds=5.0)

    monkeypatch.setattr(generator_module, "_attempt_killer_easy", _always_none)
    with pytest.raises(SolverTimeoutError, match="2 attempt"):
        generate_killer_puzzle(DifficultyTier.EASY, seed=1, max_attempts=2, timeout_seconds=5.0)


def test_generators_emit_telemetry_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Verify both generators emit structured INFO telemetry via module logger."""
    with caplog.at_level(logging.INFO, logger="sudoku_engine.generator"):
        generate_classic_puzzle(DifficultyTier.EASY, seed=1)
        generate_killer_puzzle(DifficultyTier.EASY, seed=1)

    generated_records = [
        record for record in caplog.records if getattr(record, "event", None) == "puzzle_generated"
    ]
    assert len(generated_records) == 2

    classic_rec, killer_rec = generated_records
    assert getattr(classic_rec, "variant", None) == "classic"
    assert getattr(classic_rec, "difficulty", None) == "easy"
    assert getattr(classic_rec, "attempts", 0) >= 1
    assert getattr(classic_rec, "elapsed_ms", -1.0) >= 0.0

    assert getattr(killer_rec, "variant", None) == "killer"
    assert getattr(killer_rec, "difficulty", None) == "easy"
    assert getattr(killer_rec, "attempts", 0) >= 1
    assert getattr(killer_rec, "elapsed_ms", -1.0) >= 0.0
