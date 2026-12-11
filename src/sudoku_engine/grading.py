"""Deterministic difficulty grading for Classic and Killer Sudoku puzzles."""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Mapping
from typing import Final

from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    SolverTimeoutError,
    UnsolvablePuzzleError,
)
from sudoku_engine.logical_solver import TECHNIQUE_WEIGHTS, solve_logically
from sudoku_engine.models import (
    DifficultyReport,
    DifficultyTier,
    SolveStatus,
    SudokuPuzzle,
    TechniqueName,
)
from sudoku_engine.solver import solve_puzzle
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "TECHNIQUE_WEIGHTS",
    "grade_puzzle",
]

logger = logging.getLogger(__name__)

_TECHNIQUE_TIER: Final[dict[TechniqueName, DifficultyTier]] = {
    TechniqueName.SINGLE_CELL_CAGE: DifficultyTier.EASY,
    TechniqueName.NAKED_SINGLE: DifficultyTier.EASY,
    TechniqueName.CAGE_LAST_CELL: DifficultyTier.EASY,
    TechniqueName.HIDDEN_SINGLE: DifficultyTier.EASY,
    TechniqueName.UNIQUE_CAGE_COMBINATION: DifficultyTier.MEDIUM,
    TechniqueName.RULE_OF_45: DifficultyTier.MEDIUM,
    TechniqueName.CAGE_COMBINATION_PRUNING: DifficultyTier.MEDIUM,
    TechniqueName.POINTING_PAIR: DifficultyTier.MEDIUM,
    TechniqueName.BOX_LINE_REDUCTION: DifficultyTier.MEDIUM,
    TechniqueName.NAKED_PAIR: DifficultyTier.HARD,
    TechniqueName.NAKED_TRIPLE: DifficultyTier.HARD,
    TechniqueName.HIDDEN_PAIR: DifficultyTier.HARD,
    TechniqueName.HIDDEN_TRIPLE: DifficultyTier.HARD,
    TechniqueName.CAGE_SPLITTING: DifficultyTier.EXPERT,
    TechniqueName.NAKED_CAGE_SUBSET: DifficultyTier.EXPERT,
    TechniqueName.X_WING: DifficultyTier.EXPERT,
    TechniqueName.FALLBACK_SEARCH: DifficultyTier.DIABOLICAL,
}

_TIER_ORDER: Final[dict[DifficultyTier, int]] = {
    DifficultyTier.EASY: 0,
    DifficultyTier.MEDIUM: 1,
    DifficultyTier.HARD: 2,
    DifficultyTier.EXPERT: 3,
    DifficultyTier.DIABOLICAL: 4,
}

_TIER_BASE_SCORE: Final[dict[DifficultyTier, int]] = {
    DifficultyTier.EASY: 0,
    DifficultyTier.MEDIUM: 500,
    DifficultyTier.HARD: 1500,
    DifficultyTier.EXPERT: 2800,
    DifficultyTier.DIABOLICAL: 4500,
}

_MEDIUM_THRESHOLD: Final[int] = 500
_HARD_THRESHOLD: Final[int] = 1500
_EXPERT_THRESHOLD: Final[int] = 2800
_DIABOLICAL_THRESHOLD: Final[int] = 4500

_MAX_WEIGHT_MULTIPLIER: Final[int] = 5
_FULL_WEIGHT_STEP_CAP: Final[int] = 15
_FALLBACK_STEP_PENALTY: Final[int] = 250


def _classify_score(score: int, *, required_backtracking: bool) -> DifficultyTier:
    """Map an aggregate difficulty score and backtracking flag to a ``DifficultyTier``."""
    if required_backtracking or score >= _DIABOLICAL_THRESHOLD:
        return DifficultyTier.DIABOLICAL
    if score >= _EXPERT_THRESHOLD:
        return DifficultyTier.EXPERT
    if score >= _HARD_THRESHOLD:
        return DifficultyTier.HARD
    if score >= _MEDIUM_THRESHOLD:
        return DifficultyTier.MEDIUM
    return DifficultyTier.EASY


def _compute_score(
    technique_counts: Mapping[TechniqueName, int],
    *,
    required_backtracking: bool,
) -> int:
    """Compute a deterministic numeric difficulty score from applied techniques.

    Combines the complexity tier base of the hardest applied technique, a bonus for
    the peak technique weight, weighted step applications (with gentle diminishing
    returns past 15 repetitions of the same technique so score stays monotonic
    without trivial repetitions swamping higher tiers), and an explicit penalty for
    exact-search fallback steps.

    Args:
        technique_counts: Mapping from applied technique to positive occurrence count.
        required_backtracking: Whether ``FALLBACK_SEARCH`` was required to finish.

    Returns:
        Non-negative integer difficulty score.
    """
    if not technique_counts:
        return 0

    max_tier = max(
        (_TECHNIQUE_TIER[tech] for tech in technique_counts),
        key=_TIER_ORDER.__getitem__,
    )
    if required_backtracking:
        max_tier = DifficultyTier.DIABOLICAL

    max_weight = max(TECHNIQUE_WEIGHTS[tech] for tech in technique_counts)

    application_score = 0
    for tech, count in technique_counts.items():
        weight = TECHNIQUE_WEIGHTS[tech]
        full_count = min(count, _FULL_WEIGHT_STEP_CAP)
        extra_count = max(0, count - _FULL_WEIGHT_STEP_CAP)
        extra_weight = max(1, weight // 4)
        application_score += full_count * weight + extra_count * extra_weight

    fallback_count = technique_counts.get(TechniqueName.FALLBACK_SEARCH, 0)
    fallback_penalty = _FALLBACK_STEP_PENALTY * fallback_count

    return (
        _TIER_BASE_SCORE[max_tier]
        + (max_weight * _MAX_WEIGHT_MULTIPLIER)
        + application_score
        + fallback_penalty
    )


def grade_puzzle(puzzle: SudokuPuzzle, *, timeout_seconds: float = 5.0) -> DifficultyReport:
    """Validate, verify uniqueness, and deterministically grade a Sudoku puzzle.

    First validates structural invariants via :func:`assert_valid_puzzle` and proves
    exact solution uniqueness via :func:`solve_puzzle`. Then solves the puzzle with
    the human-style logical solver and scores the resulting technique profile.

    Args:
        puzzle: Immutable Classic or Killer ``SudokuPuzzle`` instance.
        timeout_seconds: Combined wall-clock time budget in seconds.

    Returns:
        Immutable ``DifficultyReport`` containing classified tier, numeric score,
        applied technique counts, backtracking indicator, and total elapsed ms.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
        UnsolvablePuzzleError: If ``puzzle`` has zero valid solutions.
        NonUniquePuzzleError: If ``puzzle`` has two or more distinct valid solutions.
        SolverTimeoutError: If uniqueness verification or logical grading exceeds
            ``timeout_seconds``.
    """
    assert_valid_puzzle(puzzle)
    start_time = time.perf_counter()
    deadline = start_time + max(0.0, timeout_seconds)

    exact_result = solve_puzzle(
        puzzle,
        max_solutions=2,
        timeout_seconds=timeout_seconds,
    )
    if exact_result.status is SolveStatus.UNSOLVABLE:
        raise UnsolvablePuzzleError("Cannot grade puzzle because it has no valid solution.")
    if exact_result.status is SolveStatus.SOLVED_MULTIPLE:
        raise NonUniquePuzzleError(
            "Cannot grade puzzle because it admits multiple distinct solutions."
        )
    if exact_result.status is SolveStatus.TIMEOUT:
        raise SolverTimeoutError(
            f"Uniqueness verification exceeded timeout of {timeout_seconds:.3f}s."
        )

    remaining_seconds = max(0.0, deadline - time.perf_counter())
    logical_result = solve_logically(
        puzzle,
        allow_fallback=True,
        timeout_seconds=remaining_seconds,
    )
    if not logical_result.solved:
        raise SolverTimeoutError(
            f"Logical grading exceeded timeout budget of {timeout_seconds:.3f}s."
        )

    raw_counts = Counter(step.technique for step in logical_result.steps)
    technique_counts: dict[TechniqueName, int] = {
        tech: raw_counts[tech] for tech in TechniqueName if raw_counts[tech] > 0
    }
    required_backtracking = logical_result.used_backtracking
    score = _compute_score(technique_counts, required_backtracking=required_backtracking)
    tier = _classify_score(score, required_backtracking=required_backtracking)
    elapsed_ms = (time.perf_counter() - start_time) * 1000.0

    logger.info(
        "Graded %s puzzle as %s (score=%d, steps=%d, fallback=%s, elapsed_ms=%.2f)",
        puzzle.variant.value,
        tier.value,
        score,
        len(logical_result.steps),
        required_backtracking,
        elapsed_ms,
        extra={
            "event": "puzzle_graded",
            "variant": puzzle.variant.value,
            "tier": tier.value,
            "score": score,
            "step_count": len(logical_result.steps),
            "required_backtracking": required_backtracking,
            "elapsed_ms": round(elapsed_ms, 3),
        },
    )

    return DifficultyReport(
        tier=tier,
        score=score,
        technique_counts=technique_counts,
        required_backtracking=required_backtracking,
        elapsed_ms=elapsed_ms,
    )
