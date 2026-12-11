"""Unique Classic and Killer Sudoku puzzle generator with difficulty targeting.

Provides pure-Python, Django-free generation of structurally valid, uniquely
solvable Classic (optionally 180-degree rotationally symmetric) and full-coverage
Killer Sudoku puzzles verified against the exact bitmask solver and deterministic
difficulty grader.
"""

from __future__ import annotations

import itertools
import logging
import math
import random
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sudoku_engine.exceptions import (
    SolverTimeoutError,
    SudokuEngineError,
)
from sudoku_engine.grading import grade_puzzle
from sudoku_engine.logical_solver import LogicalSolveResult, solve_logically
from sudoku_engine.models import (
    ALL_DIGITS_MASK,
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    CellCoord,
    DifficultyReport,
    DifficultyTier,
    KillerCage,
    PuzzleVariant,
    SolveStatus,
    SudokuPuzzle,
    TechniqueName,
)
from sudoku_engine.solver import (
    ALL_HOUSES,
    BOX_CELLS,
    CELL_PEERS,
    COL_CELLS,
    ROW_CELLS,
    count_solutions,
    is_valid_solution,
)
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "GeneratedPuzzle",
    "generate_classic_puzzle",
    "generate_killer_puzzle",
]

logger = logging.getLogger(__name__)

_DIGIT_BIT: Final[tuple[int, ...]] = (0,) + tuple(1 << (d - 1) for d in range(1, BOARD_SIZE + 1))

_CELL_ROW: Final[tuple[int, ...]] = tuple(idx // BOARD_SIZE for idx in range(CELL_COUNT))
_CELL_COL: Final[tuple[int, ...]] = tuple(idx % BOARD_SIZE for idx in range(CELL_COUNT))
_CELL_BOX: Final[tuple[int, ...]] = tuple(
    ((idx // BOARD_SIZE) // BOX_SIZE) * BOX_SIZE + ((idx % BOARD_SIZE) // BOX_SIZE)
    for idx in range(CELL_COUNT)
)

_BOX_SETS: Final[tuple[frozenset[int], ...]] = tuple(frozenset(cells) for cells in BOX_CELLS)
_LINE_CELLS_AND_SETS: Final[tuple[tuple[tuple[int, ...], frozenset[int]], ...]] = tuple(
    (cells, frozenset(cells)) for cells in (*ROW_CELLS, *COL_CELLS)
)

_ORTHOGONAL_NEIGHBORS: Final[tuple[tuple[int, ...], ...]] = tuple(
    tuple(
        (row + dr) * BOARD_SIZE + (col + dc)
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1))
        if 0 <= row + dr < BOARD_SIZE and 0 <= col + dc < BOARD_SIZE
    )
    for row in range(BOARD_SIZE)
    for col in range(BOARD_SIZE)
)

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

_RANK_TO_TIER: Final[tuple[DifficultyTier, ...]] = (
    DifficultyTier.EASY,
    DifficultyTier.MEDIUM,
    DifficultyTier.HARD,
    DifficultyTier.EXPERT,
    DifficultyTier.DIABOLICAL,
)

_MAX_KILLER_CAGE_SIZE: Final[int] = 5
_MIN_EASY_CLASSIC_CLUES: Final[int] = 34
_MAX_EASY_CLASSIC_CLUES: Final[int] = 42


@dataclass(frozen=True, slots=True)
class GeneratedPuzzle:
    """Immutable bundle returned by Classic and Killer puzzle generators.

    Attributes:
        puzzle: Validated, uniquely solvable Classic or Killer ``SudokuPuzzle``.
        solution: Verified unique 81-element row-major solution grid.
        report: Deterministic ``DifficultyReport`` matching the requested tier.
    """

    puzzle: SudokuPuzzle
    solution: tuple[int, ...]
    report: DifficultyReport


# ---------------------------------------------------------------------------
# Parameter validation and RNG helpers
# ---------------------------------------------------------------------------


def _validate_generation_args(
    *,
    difficulty: DifficultyTier,
    seed: int | None,
    max_attempts: int,
    timeout_seconds: float,
) -> None:
    """Validate common public generator arguments before starting work.

    Args:
        difficulty: Requested target ``DifficultyTier``.
        seed: Optional integer seed for deterministic generation.
        max_attempts: Maximum generation attempts (must be ``>= 1``).
        timeout_seconds: Wall-clock generation budget in seconds (must be ``> 0``).

    Raises:
        ValueError: If any parameter has an invalid type or out-of-range value.
    """
    if not isinstance(difficulty, DifficultyTier):
        msg = f"difficulty must be a DifficultyTier, got {difficulty!r}."
        raise ValueError(msg)
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        msg = f"seed must be an integer or None, got {seed!r}."
        raise ValueError(msg)
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
        msg = f"max_attempts must be an integer >= 1, got {max_attempts!r}."
        raise ValueError(msg)
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or math.isnan(timeout_seconds)
        or math.isinf(timeout_seconds)
        or timeout_seconds <= 0.0
    ):
        msg = f"timeout_seconds must be a positive finite number, got {timeout_seconds!r}."
        raise ValueError(msg)


def _create_rng(seed: int | None) -> random.Random:
    """Create a cryptographically backed RNG by default, or a seeded RNG when requested.

    Args:
        seed: Optional explicit integer seed for deterministic unit tests or
            reproducible daily puzzle scheduling.

    Returns:
        ``secrets.SystemRandom()`` when ``seed is None``, otherwise an isolated
        ``random.Random(seed)`` instance.
    """
    if seed is None:
        return secrets.SystemRandom()
    return random.Random(seed)  # noqa: S311 - deterministic seed for reproducible puzzle generation


def _remaining_budget(deadline: float) -> float:
    """Return remaining seconds until ``deadline`` (clamped to ``0.0``)."""
    return max(0.0, deadline - time.perf_counter())


# ---------------------------------------------------------------------------
# Complete 9x9 Sudoku solution grid generation
# ---------------------------------------------------------------------------


def _generate_complete_grid(rng: random.Random) -> tuple[int, ...]:
    """Generate a random complete, valid 9x9 Sudoku grid via MRV backtracking.

    Seeds the top-left 3x3 box with a random permutation of ``1..9`` and fills
    the remaining 72 cells using randomized minimum-remaining-values selection.

    Args:
        rng: Random number generator instance.

    Returns:
        81-element row-major tuple of digits ``1..9`` satisfying all 27 houses.
    """
    grid = [0] * CELL_COUNT
    row_mask = [0] * BOARD_SIZE
    col_mask = [0] * BOARD_SIZE
    box_mask = [0] * BOARD_SIZE

    first_box_digits = list(range(1, BOARD_SIZE + 1))
    rng.shuffle(first_box_digits)
    for cell_idx, digit in zip(BOX_CELLS[0], first_box_digits, strict=True):
        bit = _DIGIT_BIT[digit]
        row = _CELL_ROW[cell_idx]
        col = _CELL_COL[cell_idx]
        grid[cell_idx] = digit
        row_mask[row] |= bit
        col_mask[col] |= bit
        box_mask[0] |= bit

    empty_cells = [idx for idx in range(CELL_COUNT) if grid[idx] == 0]

    def _backtrack(remaining: list[int]) -> bool:
        if not remaining:
            return True

        best_pos = -1
        best_count = BOARD_SIZE + 1
        best_avail = 0
        for pos, idx in enumerate(remaining):
            avail = ALL_DIGITS_MASK & ~(
                row_mask[_CELL_ROW[idx]] | col_mask[_CELL_COL[idx]] | box_mask[_CELL_BOX[idx]]
            )
            count = avail.bit_count()
            if count == 0:
                return False
            if count < best_count:
                best_count = count
                best_pos = pos
                best_avail = avail
                if count == 1:
                    break

        idx = remaining[best_pos]
        next_remaining = remaining[:best_pos] + remaining[best_pos + 1 :]
        row = _CELL_ROW[idx]
        col = _CELL_COL[idx]
        box = _CELL_BOX[idx]

        digits = [d for d in range(1, BOARD_SIZE + 1) if best_avail & _DIGIT_BIT[d]]
        if len(digits) > 1:
            rng.shuffle(digits)

        for digit in digits:
            bit = _DIGIT_BIT[digit]
            grid[idx] = digit
            row_mask[row] |= bit
            col_mask[col] |= bit
            box_mask[box] |= bit
            if _backtrack(next_remaining):
                return True
            grid[idx] = 0
            row_mask[row] ^= bit
            col_mask[col] ^= bit
            box_mask[box] ^= bit

        return False

    _backtrack(empty_cells)
    return tuple(grid)


# ---------------------------------------------------------------------------
# Fast zero-allocation bitmask Classic difficulty classifier
# ---------------------------------------------------------------------------


def _apply_safe_elim_dict(
    working: list[int],
    cands: list[int],
    raw_elims: dict[int, int],
) -> bool:
    """Apply candidate eliminations in-place if non-empty and contradiction-free."""
    effective: list[tuple[int, int]] = []
    for idx, remove_mask in raw_elims.items():
        if working[idx] != 0:
            continue
        actual = cands[idx] & remove_mask
        if actual == 0:
            continue
        if (cands[idx] & ~actual) == 0:
            return False
        effective.append((idx, actual))
    if not effective:
        return False
    for idx, actual in effective:
        cands[idx] &= ~actual
    return True


def _fast_pointing_pair(working: list[int], cands: list[int]) -> bool:
    """Apply one Pointing Pair/Triple elimination in-place, returning whether progress occurred."""
    for box_idx in range(BOARD_SIZE):
        box_cells = BOX_CELLS[box_idx]
        box_set = _BOX_SETS[box_idx]
        for digit in range(1, BOARD_SIZE + 1):
            bit = _DIGIT_BIT[digit]
            matching = [idx for idx in box_cells if working[idx] == 0 and (cands[idx] & bit) != 0]
            if not (2 <= len(matching) <= BOX_SIZE):
                continue

            row0 = _CELL_ROW[matching[0]]
            if all(_CELL_ROW[idx] == row0 for idx in matching):
                elims = {
                    idx: bit
                    for idx in ROW_CELLS[row0]
                    if idx not in box_set and working[idx] == 0 and (cands[idx] & bit) != 0
                }
                if elims and _apply_safe_elim_dict(working, cands, elims):
                    return True

            col0 = _CELL_COL[matching[0]]
            if all(_CELL_COL[idx] == col0 for idx in matching):
                elims = {
                    idx: bit
                    for idx in COL_CELLS[col0]
                    if idx not in box_set and working[idx] == 0 and (cands[idx] & bit) != 0
                }
                if elims and _apply_safe_elim_dict(working, cands, elims):
                    return True
    return False


def _fast_box_line_reduction(working: list[int], cands: list[int]) -> bool:
    """Apply one Box-Line Reduction elimination in-place, returning whether progress occurred."""
    for line_cells, line_set in _LINE_CELLS_AND_SETS:
        for digit in range(1, BOARD_SIZE + 1):
            bit = _DIGIT_BIT[digit]
            matching = [idx for idx in line_cells if working[idx] == 0 and (cands[idx] & bit) != 0]
            if not (2 <= len(matching) <= BOX_SIZE):
                continue
            box0 = _CELL_BOX[matching[0]]
            if all(_CELL_BOX[idx] == box0 for idx in matching):
                elims = {
                    idx: bit
                    for idx in BOX_CELLS[box0]
                    if idx not in line_set and working[idx] == 0 and (cands[idx] & bit) != 0
                }
                if elims and _apply_safe_elim_dict(working, cands, elims):
                    return True
    return False


def _fast_naked_subset(working: list[int], cands: list[int], size: int) -> bool:
    """Apply one Classic Naked Pair (``size=2``) or Triple (``size=3``) elimination in-place."""
    for house in ALL_HOUSES:
        eligible = [
            idx for idx in house if working[idx] == 0 and 2 <= cands[idx].bit_count() <= size
        ]
        if len(eligible) < size:
            continue
        for subset in itertools.combinations(eligible, size):
            union_mask = 0
            for idx in subset:
                union_mask |= cands[idx]
            if union_mask.bit_count() != size:
                continue
            subset_set = set(subset)
            elims = {
                idx: cands[idx] & union_mask
                for idx in house
                if idx not in subset_set and working[idx] == 0 and (cands[idx] & union_mask) != 0
            }
            if elims and _apply_safe_elim_dict(working, cands, elims):
                return True
    return False


def _fast_hidden_subset(working: list[int], cands: list[int], size: int) -> bool:
    """Apply one Classic Hidden Pair (``size=2``) or Triple (``size=3``) elimination in-place."""
    for house in ALL_HOUSES:
        digit_pos: list[tuple[int, int]] = []
        for digit in range(1, BOARD_SIZE + 1):
            bit = _DIGIT_BIT[digit]
            pos_mask = 0
            count = 0
            for local_i, idx in enumerate(house):
                if working[idx] == 0 and (cands[idx] & bit) != 0:
                    pos_mask |= 1 << local_i
                    count += 1
            if 2 <= count <= size:
                digit_pos.append((bit, pos_mask))

        if len(digit_pos) < size:
            continue
        for combo in itertools.combinations(digit_pos, size):
            pos_union = 0
            keep_mask = 0
            for bit, pos_mask in combo:
                pos_union |= pos_mask
                keep_mask |= bit
            if pos_union.bit_count() != size:
                continue
            elims: dict[int, int] = {}
            rem = pos_union
            while rem:
                lsb = rem & -rem
                idx = house[lsb.bit_length() - 1]
                rem ^= lsb
                remove_mask = cands[idx] & ~keep_mask
                if remove_mask:
                    elims[idx] = remove_mask
            if elims and _apply_safe_elim_dict(working, cands, elims):
                return True
    return False


def _fast_x_wing(working: list[int], cands: list[int]) -> bool:
    """Apply one row-based or column-based X-Wing elimination in-place."""
    # Row-based X-Wing
    for digit in range(1, BOARD_SIZE + 1):
        bit = _DIGIT_BIT[digit]
        row_pairs: list[tuple[int, int, int]] = []
        for row_idx in range(BOARD_SIZE):
            cols = [
                _CELL_COL[idx]
                for idx in ROW_CELLS[row_idx]
                if working[idx] == 0 and (cands[idx] & bit) != 0
            ]
            if len(cols) == 2:
                row_pairs.append((row_idx, cols[0], cols[1]))
        for (r1, c1a, c2a), (r2, c1b, c2b) in itertools.combinations(row_pairs, 2):
            if c1a != c1b or c2a != c2b:
                continue
            elims: dict[int, int] = {}
            for col_idx in (c1a, c2a):
                for idx in COL_CELLS[col_idx]:
                    if _CELL_ROW[idx] not in (r1, r2) and working[idx] == 0 and (cands[idx] & bit):
                        elims[idx] = bit
            if elims and _apply_safe_elim_dict(working, cands, elims):
                return True

    # Column-based X-Wing
    for digit in range(1, BOARD_SIZE + 1):
        bit = _DIGIT_BIT[digit]
        col_pairs: list[tuple[int, int, int]] = []
        for col_idx in range(BOARD_SIZE):
            rows = [
                _CELL_ROW[idx]
                for idx in COL_CELLS[col_idx]
                if working[idx] == 0 and (cands[idx] & bit) != 0
            ]
            if len(rows) == 2:
                col_pairs.append((col_idx, rows[0], rows[1]))
        for (c1, r1a, r2a), (c2, r1b, r2b) in itertools.combinations(col_pairs, 2):
            if r1a != r1b or r2a != r2b:
                continue
            elims = {}
            for row_idx in (r1a, r2a):
                for idx in ROW_CELLS[row_idx]:
                    if _CELL_COL[idx] not in (c1, c2) and working[idx] == 0 and (cands[idx] & bit):
                        elims[idx] = bit
            if elims and _apply_safe_elim_dict(working, cands, elims):
                return True

    return False


def _classify_classic_fast(
    grid: Sequence[int],
    *,
    max_rank: int,
) -> DifficultyTier | None:
    """Fast pure-bitmask Classic difficulty classifier matching ``logical_solver.py``.

    Runs the exact Classic technique ladder (Naked/Hidden Singles -> Pointing Pair /
    Box-Line Reduction -> Naked/Hidden Pair & Triple -> X-Wing) up to ``max_rank``
    with zero ``SolveStep`` allocations, aborting immediately if human logic stalls
    or would exceed ``max_rank``.

    Args:
        grid: 81-element Classic Sudoku grid (``0`` for empty, ``1..9`` for given).
        max_rank: Maximum permitted tier rank (``0``=EASY .. ``3``=EXPERT).

    Returns:
        Classified :class:`DifficultyTier` in ``EASY..EXPERT`` if solved within
        ``max_rank``, or ``None`` if stalled (non-unique or harder than ``max_rank``).
    """
    working = list(grid)
    cands = [0 if val != 0 else ALL_DIGITS_MASK for val in working]
    unsolved = 0
    for idx, val in enumerate(working):
        if val == 0:
            unsolved += 1
        else:
            bit = _DIGIT_BIT[val]
            for peer in CELL_PEERS[idx]:
                if working[peer] == 0:
                    cands[peer] &= ~bit

    highest_rank = 0

    while unsolved > 0:
        # 1. Drain Naked Singles.
        progressed = False
        for idx in range(CELL_COUNT):
            if working[idx] != 0:
                continue
            mask = cands[idx]
            if mask == 0:
                return None
            if (mask & (mask - 1)) == 0:
                working[idx] = mask.bit_length()
                cands[idx] = 0
                unsolved -= 1
                progressed = True
                for peer in CELL_PEERS[idx]:
                    if working[peer] == 0:
                        cands[peer] &= ~mask
        if progressed:
            continue

        # 2. Hidden Singles.
        for house in ALL_HOUSES:
            seen_once = 0
            seen_twice = 0
            placed = 0
            for cell in house:
                val = working[cell]
                if val != 0:
                    placed |= _DIGIT_BIT[val]
                else:
                    mask = cands[cell]
                    seen_twice |= seen_once & mask
                    seen_once |= mask
            hidden_bits = (seen_once & ~seen_twice) & ~placed
            if hidden_bits:
                for cell in house:
                    if working[cell] != 0:
                        continue
                    forced = cands[cell] & hidden_bits
                    if forced:
                        if (forced & (forced - 1)) != 0:
                            return None
                        working[cell] = forced.bit_length()
                        cands[cell] = 0
                        unsolved -= 1
                        progressed = True
                        for peer in CELL_PEERS[cell]:
                            if working[peer] == 0:
                                cands[peer] &= ~forced
                if progressed:
                    break
        if progressed:
            continue

        # 3. MEDIUM: Pointing Pair / Box-Line Reduction.
        if max_rank < 1:
            return None
        if _fast_pointing_pair(working, cands) or _fast_box_line_reduction(working, cands):
            highest_rank = max(highest_rank, 1)
            continue

        # 4. HARD: Naked Pair/Triple, Hidden Pair/Triple.
        if max_rank < 2:
            return None
        if (
            _fast_naked_subset(working, cands, 2)
            or _fast_naked_subset(working, cands, 3)
            or _fast_hidden_subset(working, cands, 2)
            or _fast_hidden_subset(working, cands, 3)
        ):
            highest_rank = max(highest_rank, 2)
            continue

        # 5. EXPERT: X-Wing.
        if max_rank < 3:
            return None
        if _fast_x_wing(working, cands):
            highest_rank = max(highest_rank, 3)
            continue

        return None

    return _RANK_TO_TIER[highest_rank]


def _infer_logical_tier(result: LogicalSolveResult) -> DifficultyTier | None:
    """Return the inferred difficulty tier of a completed human-logic solve, or ``None``."""
    if not result.solved:
        return None
    if result.used_backtracking:
        return DifficultyTier.DIABOLICAL
    if not result.steps:
        return DifficultyTier.EASY
    return max(
        (_TECHNIQUE_TIER[step.technique] for step in result.steps),
        key=_TIER_ORDER.__getitem__,
    )


def _classic_clue_units(*, symmetric: bool) -> list[tuple[int, ...]]:
    """Build clue-digging units for Classic Sudoku (paired 180° symmetric or single cells)."""
    if not symmetric:
        return [(idx,) for idx in range(CELL_COUNT)]
    units: list[tuple[int, ...]] = [(idx, CELL_COUNT - 1 - idx) for idx in range(CELL_COUNT // 2)]
    units.append((CELL_COUNT // 2,))
    return units


# ---------------------------------------------------------------------------
# Classic Sudoku generation strategies
# ---------------------------------------------------------------------------


def _attempt_classic_easy(
    solution: tuple[int, ...],
    *,
    symmetric: bool,
    rng: random.Random,
) -> SudokuPuzzle:
    """Dig clues from ``solution`` while preserving singles-only ``EASY`` solvability."""
    grid = list(solution)
    units = _classic_clue_units(symmetric=symmetric)
    rng.shuffle(units)
    target_clues = rng.randint(_MIN_EASY_CLASSIC_CLUES, _MAX_EASY_CLASSIC_CLUES)
    clues_remaining = CELL_COUNT

    for unit in units:
        if clues_remaining - len(unit) < target_clues:
            continue
        saved = [grid[idx] for idx in unit]
        for idx in unit:
            grid[idx] = 0
        if _classify_classic_fast(grid, max_rank=0) is DifficultyTier.EASY:
            clues_remaining -= len(unit)
        else:
            for idx, val in zip(unit, saved, strict=True):
                grid[idx] = val

    return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)


def _attempt_classic_medium_or_hard(
    solution: tuple[int, ...],
    *,
    target: DifficultyTier,
    symmetric: bool,
    rng: random.Random,
    deadline: float,
) -> SudokuPuzzle | None:
    """Dig clues using fast bitmask logic-bounded search for ``MEDIUM`` or ``HARD`` Classic."""
    target_rank = _TIER_ORDER[target]
    grid = list(solution)
    units = _classic_clue_units(symmetric=symmetric)
    rng.shuffle(units)

    # Biasing 2-3 random digits early increases locked-candidate & subset interactions.
    if rng.random() < 0.6:
        sample_count = 2 if target is DifficultyTier.MEDIUM else 3
        focus_digits = set(rng.sample(range(1, BOARD_SIZE + 1), sample_count))
        units.sort(key=lambda unit: 0 if any(solution[idx] in focus_digits for idx in unit) else 1)

    removed_units: list[tuple[int, ...]] = []
    skipped_units: list[tuple[int, ...]] = []
    current_tier = DifficultyTier.EASY

    for unit in units:
        if _remaining_budget(deadline) <= 0.0:
            return None
        saved = [grid[idx] for idx in unit]
        for idx in unit:
            grid[idx] = 0
        tier = _classify_classic_fast(grid, max_rank=target_rank)
        if tier is None:
            for idx, val in zip(unit, saved, strict=True):
                grid[idx] = val
            skipped_units.append(unit)
            continue

        removed_units.append(unit)
        current_tier = tier
        if tier is target:
            return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)

    # Fast local-search perturbations: restore 1 removed unit and re-probe skipped units.
    if target is DifficultyTier.MEDIUM:
        max_perturbations = 2
    else:
        max_perturbations = 4 if current_tier is DifficultyTier.MEDIUM else 1
    for _ in range(max_perturbations):
        if _remaining_budget(deadline) <= 0.0 or not removed_units or not skipped_units:
            break
        restore_idx = rng.randrange(len(removed_units))
        restored = removed_units.pop(restore_idx)
        for idx in restored:
            grid[idx] = solution[idx]

        probe_order = skipped_units[:]
        rng.shuffle(probe_order)
        still_skipped: list[tuple[int, ...]] = [restored]
        for unit in probe_order:
            if _remaining_budget(deadline) <= 0.0:
                return None
            saved = [grid[idx] for idx in unit]
            for idx in unit:
                grid[idx] = 0
            tier = _classify_classic_fast(grid, max_rank=target_rank)
            if tier is None:
                for idx, val in zip(unit, saved, strict=True):
                    grid[idx] = val
                still_skipped.append(unit)
                continue

            removed_units.append(unit)
            current_tier = tier
            if tier is target:
                return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)
        skipped_units = still_skipped

    if current_tier is target:
        return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)
    return None


def _carve_xwing_skeleton(
    solution: tuple[int, ...],
    *,
    digit: int,
    line1: int,
    line2: int,
    cross1: int,
    cross2: int,
    elim_line: int,
    elim_cross: int,
    row_based: bool,
    symmetric: bool,
) -> tuple[set[int], set[int], set[int]] | None:
    """Build ``(must_empty, forbidden_dig, key_digits)`` for an X-Wing skeleton.

    Preserves the four non-X-Wing ``digit`` shield givens so ``digit`` has at most
    two candidate positions in ``line1`` and ``line2``, while emptying the four
    X-Wing corners, the elimination target cell, and the boxes that would otherwise
    block ``digit`` from appearing as a candidate in those cells.

    Returns:
        ``(must_empty, forbidden_dig, key_digits)`` if compatible with ``symmetric``,
        otherwise ``None``.
    """

    def _to_idx(line: int, cross: int) -> int:
        return line * BOARD_SIZE + cross if row_based else cross * BOARD_SIZE + line

    digit_pos_by_line = [0] * BOARD_SIZE
    for line in range(BOARD_SIZE):
        for cross in range(BOARD_SIZE):
            if solution[_to_idx(line, cross)] == digit:
                digit_pos_by_line[line] = cross
                break

    corner_a = _to_idx(line1, cross1)
    corner_b = _to_idx(line1, cross2)
    corner_c = _to_idx(line2, cross1)
    corner_d = _to_idx(line2, cross2)
    target_e = _to_idx(elim_line, elim_cross)
    elim_line_d = _to_idx(elim_line, digit_pos_by_line[elim_line])

    must_empty_boxes = {
        _CELL_BOX[corner_a],
        _CELL_BOX[corner_b],
        _CELL_BOX[corner_c],
        _CELL_BOX[corner_d],
        _CELL_BOX[target_e],
    }

    must_empty: set[int] = {corner_a, corner_b, corner_c, corner_d, target_e, elim_line_d}
    for line in range(BOARD_SIZE):
        idx = _to_idx(line, digit_pos_by_line[line])
        if _CELL_BOX[idx] in must_empty_boxes:
            must_empty.add(idx)

    keep_d_cells = {
        _to_idx(line, digit_pos_by_line[line])
        for line in range(BOARD_SIZE)
        if _to_idx(line, digit_pos_by_line[line]) not in must_empty
    }
    if not keep_d_cells:
        return None

    if symmetric:
        must_empty = must_empty | {CELL_COUNT - 1 - idx for idx in must_empty}
        if must_empty & keep_d_cells:
            return None

    keep_d_crosses = {(_CELL_COL[idx] if row_based else _CELL_ROW[idx]) for idx in keep_d_cells}
    keep_d_boxes = {_CELL_BOX[idx] for idx in keep_d_cells}

    forbidden_dig: set[int] = set(keep_d_cells)
    corners = {corner_a, corner_b, corner_c, corner_d}
    for line in (line1, line2):
        for cross in range(BOARD_SIZE):
            idx = _to_idx(line, cross)
            if idx in corners:
                continue
            if cross not in keep_d_crosses and _CELL_BOX[idx] not in keep_d_boxes:
                forbidden_dig.add(idx)

    if symmetric:
        forbidden_dig |= {CELL_COUNT - 1 - idx for idx in forbidden_dig}
        if forbidden_dig & must_empty:
            return None

    key_digits = {digit, solution[corner_b], solution[corner_c], solution[target_e]}
    return must_empty, forbidden_dig, key_digits


def _attempt_classic_expert(
    solution: tuple[int, ...],
    *,
    symmetric: bool,
    rng: random.Random,
    deadline: float,
) -> SudokuPuzzle | None:
    """Construct a Classic ``EXPERT`` puzzle requiring ``X_WING`` without backtracking."""
    digits = list(range(1, BOARD_SIZE + 1))
    rng.shuffle(digits)
    orientations = [True, False]
    rng.shuffle(orientations)

    skeletons_tried = 0
    max_skeletons_per_grid = 10 if symmetric else 5

    for row_based in orientations:
        for digit in digits:
            if skeletons_tried >= max_skeletons_per_grid or _remaining_budget(deadline) <= 0.0:
                return None

            digit_pos = [0] * BOARD_SIZE
            for line in range(BOARD_SIZE):
                for cross in range(BOARD_SIZE):
                    idx = line * BOARD_SIZE + cross if row_based else cross * BOARD_SIZE + line
                    if solution[idx] == digit:
                        digit_pos[line] = cross
                        break

            line_pairs = [
                (l1, l2)
                for l1 in range(BOARD_SIZE)
                for l2 in range(l1 + 1, BOARD_SIZE)
                if l1 // BOX_SIZE != l2 // BOX_SIZE
                and digit_pos[l1] // BOX_SIZE != digit_pos[l2] // BOX_SIZE
            ]
            rng.shuffle(line_pairs)

            for line1, line2 in line_pairs[:3]:
                if skeletons_tried >= max_skeletons_per_grid or _remaining_budget(deadline) <= 0.0:
                    return None
                cross1, cross2 = digit_pos[line1], digit_pos[line2]
                band3 = 3 - (line1 // BOX_SIZE) - (line2 // BOX_SIZE)
                elim_lines = [
                    line
                    for line in range(band3 * BOX_SIZE, (band3 + 1) * BOX_SIZE)
                    if digit_pos[line] not in (cross1, cross2)
                ]
                if not elim_lines:
                    continue
                elim_line = rng.choice(elim_lines)
                elim_cross = rng.choice((cross1, cross2))

                skeleton = _carve_xwing_skeleton(
                    solution,
                    digit=digit,
                    line1=line1,
                    line2=line2,
                    cross1=cross1,
                    cross2=cross2,
                    elim_line=elim_line,
                    elim_cross=elim_cross,
                    row_based=row_based,
                    symmetric=symmetric,
                )
                if skeleton is None:
                    continue

                must_empty, forbidden_dig, key_digits = skeleton
                grid = [0 if idx in must_empty else solution[idx] for idx in range(CELL_COUNT)]
                base_tier = _classify_classic_fast(grid, max_rank=3)
                if base_tier is None:
                    continue
                if base_tier is DifficultyTier.EXPERT:
                    return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)

                skeletons_tried += 1
                all_units = _classic_clue_units(symmetric=symmetric)
                dig_units = [
                    unit
                    for unit in all_units
                    if all(idx not in must_empty and idx not in forbidden_dig for idx in unit)
                ]
                rng.shuffle(dig_units)
                dig_units.sort(
                    key=lambda unit: 0 if any(solution[idx] in key_digits for idx in unit) else 1
                )

                removed_units: list[tuple[int, ...]] = []
                skipped_units: list[tuple[int, ...]] = []

                for unit in dig_units:
                    if _remaining_budget(deadline) <= 0.0:
                        return None
                    saved = [grid[idx] for idx in unit]
                    for idx in unit:
                        grid[idx] = 0
                    tier = _classify_classic_fast(grid, max_rank=3)
                    if tier is None:
                        for idx, val in zip(unit, saved, strict=True):
                            grid[idx] = val
                        skipped_units.append(unit)
                        continue
                    removed_units.append(unit)
                    if tier is DifficultyTier.EXPERT:
                        return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)

                # One quick perturbation pass per skeleton if we made substantial progress.
                if removed_units and skipped_units and _remaining_budget(deadline) > 0.0:
                    restored = removed_units.pop(rng.randrange(len(removed_units)))
                    for idx in restored:
                        grid[idx] = solution[idx]
                    rng.shuffle(skipped_units)
                    for unit in skipped_units:
                        if _remaining_budget(deadline) <= 0.0:
                            return None
                        saved = [grid[idx] for idx in unit]
                        for idx in unit:
                            grid[idx] = 0
                        tier = _classify_classic_fast(grid, max_rank=3)
                        if tier is None:
                            for idx, val in zip(unit, saved, strict=True):
                                grid[idx] = val
                            continue
                        if tier is DifficultyTier.EXPERT:
                            return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)

    return None


def _attempt_classic_diabolical(
    solution: tuple[int, ...],
    *,
    symmetric: bool,
    rng: random.Random,
    deadline: float,
) -> SudokuPuzzle | None:
    """Dig a minimal unique Classic puzzle requiring backtracking (``DIABOLICAL``)."""
    grid = list(solution)
    units = _classic_clue_units(symmetric=symmetric)
    rng.shuffle(units)

    for unit in units:
        rem = _remaining_budget(deadline)
        if rem <= 0.0:
            return None
        saved = [grid[idx] for idx in unit]
        for idx in unit:
            grid[idx] = 0
        candidate = SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)
        res = count_solutions(candidate, limit=2, timeout_seconds=min(rem, 0.5))
        if not res.is_unique:
            for idx, val in zip(unit, saved, strict=True):
                grid[idx] = val

    if _classify_classic_fast(grid, max_rank=3) is not None:
        return None
    return SudokuPuzzle(grid=tuple(grid), variant=PuzzleVariant.CLASSIC)


# ---------------------------------------------------------------------------
# Killer Sudoku cage construction, repair, and tier steering
# ---------------------------------------------------------------------------


def _indices_are_contiguous(cells: Sequence[int]) -> bool:
    """Return ``True`` iff flat board indices in ``cells`` are 4-connected."""
    if not cells:
        return False
    cell_set = set(cells)
    stack = [cells[0]]
    visited = {cells[0]}
    while stack:
        current = stack.pop()
        for neighbor in _ORTHOGONAL_NEIGHBORS[current]:
            if neighbor in cell_set and neighbor not in visited:
                visited.add(neighbor)
                stack.append(neighbor)
    return len(visited) == len(cell_set)


def _cages_to_puzzle(
    solution: tuple[int, ...],
    cage_groups: Sequence[Sequence[int]],
) -> SudokuPuzzle:
    """Convert index-based cage groups and ``solution`` into a 0-given Killer ``SudokuPuzzle``."""
    cages: list[KillerCage] = []
    for group in cage_groups:
        coords = tuple(sorted(CellCoord.from_index(idx) for idx in group))
        target_sum = sum(solution[idx] for idx in group)
        cages.append(KillerCage(cells=coords, target_sum=target_sum))
    cages.sort(key=lambda cage: cage.top_left)
    return SudokuPuzzle(
        grid=(0,) * CELL_COUNT,
        variant=PuzzleVariant.KILLER,
        cages=tuple(cages),
        require_full_cage_coverage=True,
    )


def _partition_killer_cages(
    solution: tuple[int, ...],
    rng: random.Random,
    *,
    size_weights: dict[int, float],
    allow_singles: bool,
) -> list[list[int]]:
    """Partition all 81 cells of ``solution`` into contiguous distinct-digit cages.

    Args:
        solution: Complete valid 9x9 solution grid.
        rng: Random number generator instance.
        size_weights: Target cage size distribution mapping size -> positive weight.
        allow_singles: Whether 1-cell cages are permitted to remain unmerged.

    Returns:
        List of non-empty lists of flat board indices partitioning ``0..80``.
    """
    sizes = list(size_weights.keys())
    weights = list(size_weights.values())
    cages: list[list[int]] = []

    for _ in range(5):
        assigned = [-1] * CELL_COUNT
        cages = []
        order = list(range(CELL_COUNT))
        rng.shuffle(order)

        for start in order:
            if assigned[start] != -1:
                continue
            target_size = rng.choices(sizes, weights=weights, k=1)[0]
            cage = [start]
            used_digits = {solution[start]}
            cage_id = len(cages)
            assigned[start] = cage_id

            while len(cage) < target_size:
                frontier = [
                    neighbor
                    for cell in cage
                    for neighbor in _ORTHOGONAL_NEIGHBORS[cell]
                    if assigned[neighbor] == -1 and solution[neighbor] not in used_digits
                ]
                if not frontier:
                    break
                nxt = rng.choice(frontier)
                cage.append(nxt)
                used_digits.add(solution[nxt])
                assigned[nxt] = cage_id
            cages.append(cage)

        if allow_singles:
            return cages

        # Absorb any accidental 1-cell cages into adjacent cages or borrow a neighbor leaf.
        for cid, cage in enumerate(cages):
            if len(cage) != 1:
                continue
            cell = cage[0]
            digit = solution[cell]
            merge_targets = [
                assigned[neighbor]
                for neighbor in _ORTHOGONAL_NEIGHBORS[cell]
                if assigned[neighbor] != cid
                and len(cages[assigned[neighbor]]) < _MAX_KILLER_CAGE_SIZE
                and all(solution[other] != digit for other in cages[assigned[neighbor]])
            ]
            if merge_targets:
                target_cid = min(merge_targets, key=lambda idx: len(cages[idx]))
                cages[target_cid].append(cell)
                assigned[cell] = target_cid
                cage.clear()
                continue

            # Borrow a leaf cell from an adjacent >=3-cell cage to form a valid 2-cell cage.
            for neighbor in _ORTHOGONAL_NEIGHBORS[cell]:
                nb_cid = assigned[neighbor]
                if nb_cid == cid or len(cages[nb_cid]) < 3:
                    continue
                if solution[neighbor] == digit:
                    continue
                rem_nb = [other for other in cages[nb_cid] if other != neighbor]
                if _indices_are_contiguous(rem_nb):
                    cages[nb_cid] = rem_nb
                    cage.append(neighbor)
                    assigned[neighbor] = cid
                    break

        cleaned = [grp for grp in cages if grp]
        if all(len(grp) >= 2 for grp in cleaned):
            return cleaned

    return [grp for grp in cages if grp]


def _run_killer_easy_only(
    solution: tuple[int, ...],
    cages: Sequence[Sequence[int]],
) -> list[int]:
    """Simulate only ``EASY``-tier Killer techniques and return the resulting grid.

    Applies ``SINGLE_CELL_CAGE``, ``NAKED_SINGLE``, ``CAGE_LAST_CELL``, and
    ``HIDDEN_SINGLE`` to fixpoint, matching the exact ``EASY`` technique set in
    :mod:`sudoku_engine.grading`.
    """
    grid = [0] * CELL_COUNT
    cands = [ALL_DIGITS_MASK] * CELL_COUNT
    cage_sums = [sum(solution[idx] for idx in cage) for cage in cages]
    cell_to_cage = [0] * CELL_COUNT
    for cid, cage in enumerate(cages):
        for idx in cage:
            cell_to_cage[idx] = cid

    def _place(cell_idx: int, digit: int) -> None:
        bit = _DIGIT_BIT[digit]
        grid[cell_idx] = digit
        cands[cell_idx] = 0
        for peer in CELL_PEERS[cell_idx]:
            if grid[peer] == 0:
                cands[peer] &= ~bit
        for mate in cages[cell_to_cage[cell_idx]]:
            if mate != cell_idx and grid[mate] == 0:
                cands[mate] &= ~bit

    for cid, cage in enumerate(cages):
        if len(cage) == 1:
            _place(cage[0], cage_sums[cid])

    while True:
        progressed = False
        for idx in range(CELL_COUNT):
            if grid[idx] == 0:
                mask = cands[idx]
                if mask != 0 and (mask & (mask - 1)) == 0:
                    _place(idx, mask.bit_length())
                    progressed = True
        if progressed:
            continue

        for cid, cage in enumerate(cages):
            if len(cage) < 2:
                continue
            empty = [idx for idx in cage if grid[idx] == 0]
            if len(empty) == 1:
                placed_sum = sum(grid[idx] for idx in cage if grid[idx] != 0)
                digit = cage_sums[cid] - placed_sum
                if 1 <= digit <= BOARD_SIZE and (cands[empty[0]] & _DIGIT_BIT[digit]):
                    _place(empty[0], digit)
                    progressed = True
        if progressed:
            continue

        for house in ALL_HOUSES:
            seen_once = 0
            seen_twice = 0
            placed_mask = 0
            for cell in house:
                val = grid[cell]
                if val != 0:
                    placed_mask |= _DIGIT_BIT[val]
                else:
                    mask = cands[cell]
                    seen_twice |= seen_once & mask
                    seen_once |= mask
            hidden = (seen_once & ~seen_twice) & ~placed_mask
            if hidden:
                for cell in house:
                    if grid[cell] == 0:
                        forced = cands[cell] & hidden
                        if forced and (forced & (forced - 1)) == 0:
                            _place(cell, forced.bit_length())
                            progressed = True
                if progressed:
                    break

        if not progressed:
            break

    return grid


def _attempt_killer_easy(
    solution: tuple[int, ...],
    rng: random.Random,
) -> SudokuPuzzle:
    """Construct a 0-given full-coverage Killer puzzle solvable by ``EASY`` logic only."""
    cages = _partition_killer_cages(
        solution,
        rng,
        size_weights={2: 0.35, 3: 0.50, 4: 0.15},
        allow_singles=False,
    )

    while True:
        solved_grid = _run_killer_easy_only(solution, cages)
        if all(val != 0 for val in solved_grid):
            break

        candidates: list[tuple[int, int, int]] = []
        for cid, cage in enumerate(cages):
            if len(cage) < 2:
                continue
            for cell in cage:
                if solved_grid[cell] != 0:
                    continue
                remainder = [other for other in cage if other != cell]
                if _indices_are_contiguous(remainder):
                    priority = 0 if len(cage) >= 3 else 1
                    candidates.append((priority, cid, cell))

        if not candidates:
            break

        min_priority = min(item[0] for item in candidates)
        best_pool = [item for item in candidates if item[0] == min_priority]
        _, chosen_cid, chosen_cell = rng.choice(best_pool)
        cages[chosen_cid] = [other for other in cages[chosen_cid] if other != chosen_cell]
        cages.append([chosen_cell])

    # Compact redundant 1-cell cages by merging back whenever EASY-only still finishes.
    single_cids = [cid for cid, cage in enumerate(cages) if len(cage) == 1]
    rng.shuffle(single_cids)
    for cid in single_cids:
        if len(cages[cid]) != 1:
            continue
        cell = cages[cid][0]
        digit = solution[cell]
        cell_to_cid = {member: owner for owner, grp in enumerate(cages) for member in grp}
        neighbor_cids = list(
            {cell_to_cid[nb] for nb in _ORTHOGONAL_NEIGHBORS[cell] if cell_to_cid[nb] != cid}
        )
        rng.shuffle(neighbor_cids)
        for target_cid in neighbor_cids:
            target_cage = cages[target_cid]
            if len(target_cage) >= 4:
                continue
            if any(solution[other] == digit for other in target_cage):
                continue
            target_cage.append(cell)
            cages[cid] = []
            compact = [grp for grp in cages if grp]
            if all(val != 0 for val in _run_killer_easy_only(solution, compact)):
                break
            target_cage.pop()
            cages[cid] = [cell]

    final_cages = [grp for grp in cages if grp]
    return _cages_to_puzzle(solution, final_cages)


def _split_cage_contiguous(
    cage: Sequence[int],
    *,
    min_part_size: int,
    rng: random.Random,
    diff_solutions: tuple[tuple[int, ...], tuple[int, ...]] | None = None,
) -> tuple[list[int], list[int]] | None:
    """Split ``cage`` into two orthogonally contiguous parts of size ``>= min_part_size``."""
    if len(cage) < 2 * min_part_size:
        return None

    cage_set = set(cage)
    seeds = list(cage)
    rng.shuffle(seeds)
    target_part_size = len(cage) // 2
    fallback_split: tuple[list[int], list[int]] | None = None

    for start in seeds:
        part1 = [start]
        part1_set = {start}
        while len(part1) < target_part_size:
            frontier = [
                nb
                for cell in part1
                for nb in _ORTHOGONAL_NEIGHBORS[cell]
                if nb in cage_set and nb not in part1_set
            ]
            if not frontier:
                break
            nxt = rng.choice(frontier)
            part1.append(nxt)
            part1_set.add(nxt)

        part2 = [cell for cell in cage if cell not in part1_set]
        if (
            len(part1) >= min_part_size
            and len(part2) >= min_part_size
            and _indices_are_contiguous(part1)
            and _indices_are_contiguous(part2)
        ):
            if diff_solutions is None:
                return part1, part2
            sol0, sol1 = diff_solutions
            if sum(sol0[idx] for idx in part1) != sum(sol1[idx] for idx in part1):
                return part1, part2
            if fallback_split is None:
                fallback_split = (part1, part2)

    return fallback_split


def _repair_killer_uniqueness(
    solution: tuple[int, ...],
    cages: list[list[int]],
    rng: random.Random,
    *,
    deadline: float,
    max_steps: int = 16,
) -> list[list[int]] | None:
    """Iteratively break multi-solution Killer ambiguities without creating 1-cell cages."""
    working = [list(cage) for cage in cages]
    min_part = 2

    for _ in range(max_steps):
        rem = _remaining_budget(deadline)
        if rem <= 0.0:
            return None
        puzzle = _cages_to_puzzle(solution, working)
        res = count_solutions(puzzle, limit=2, timeout_seconds=min(rem, 0.35))
        if res.is_unique:
            return working
        if res.status is not SolveStatus.SOLVED_MULTIPLE or len(res.solutions) < 2:
            return None

        sol0, sol1 = res.solutions[0], res.solutions[1]
        diff_cells = {idx for idx in range(CELL_COUNT) if sol0[idx] != sol1[idx]}
        cell_to_cid = {cell: cid for cid, grp in enumerate(working) for cell in grp}

        # Strategy 1: split a >=4-cell cage overlapping diff_cells into two >=2-cell cages.
        splittable = [
            cid
            for cid, grp in enumerate(working)
            if len(grp) >= 2 * min_part and any(cell in diff_cells for cell in grp)
        ]
        rng.shuffle(splittable)
        progressed = False
        for cid in splittable:
            split = _split_cage_contiguous(
                working[cid],
                min_part_size=min_part,
                rng=rng,
                diff_solutions=(sol0, sol1),
            )
            if split is not None:
                part1, part2 = split
                working[cid] = part1
                working.append(part2)
                progressed = True
                break
        if progressed:
            continue

        # Strategy 2: shift a differing boundary cell into a neighboring cage.
        diff_order = list(diff_cells)
        rng.shuffle(diff_order)
        for cell in diff_order:
            cid_a = cell_to_cid[cell]
            cage_a = working[cid_a]
            if len(cage_a) <= min_part:
                continue
            rem_a = [other for other in cage_a if other != cell]
            if not _indices_are_contiguous(rem_a):
                continue
            neighbors = [nb for nb in _ORTHOGONAL_NEIGHBORS[cell] if cell_to_cid[nb] != cid_a]
            rng.shuffle(neighbors)
            for nb in neighbors:
                cid_b = cell_to_cid[nb]
                cage_b = working[cid_b]
                if len(cage_b) >= _MAX_KILLER_CAGE_SIZE:
                    continue
                if any(solution[other] == solution[cell] for other in cage_b):
                    continue
                new_b = [*cage_b, cell]
                if sum(sol0[idx] for idx in new_b) != sum(sol1[idx] for idx in new_b):
                    working[cid_a] = rem_a
                    working[cid_b] = new_b
                    progressed = True
                    break
            if progressed:
                break
        if progressed:
            continue

        # Strategy 3: merge two adjacent small cages touching diff_cells and re-cut differently.
        for cell in diff_order:
            cid_a = cell_to_cid[cell]
            cage_a = working[cid_a]
            neighbors = [nb for nb in _ORTHOGONAL_NEIGHBORS[cell] if cell_to_cid[nb] != cid_a]
            rng.shuffle(neighbors)
            for nb in neighbors:
                cid_b = cell_to_cid[nb]
                cage_b = working[cid_b]
                combined = cage_a + cage_b
                if len(combined) < 4 or len(combined) > 6:
                    continue
                split = _split_cage_contiguous(
                    combined,
                    min_part_size=min_part,
                    rng=rng,
                    diff_solutions=(sol0, sol1),
                )
                if split is None:
                    continue
                part1, part2 = split
                if (
                    len({solution[i] for i in part1}) == len(part1)
                    and len({solution[i] for i in part2}) == len(part2)
                    and set(part1) != set(cage_a)
                    and set(part1) != set(cage_b)
                ):
                    working[cid_a] = part1
                    working[cid_b] = part2
                    progressed = True
                    break
            if progressed:
                break
        if not progressed:
            return None

    return None


def _evaluate_killer_tier(
    solution: tuple[int, ...],
    cages: Sequence[Sequence[int]],
    *,
    deadline: float,
) -> tuple[DifficultyTier | None, LogicalSolveResult | None]:
    """Classify a unique Killer cage partition using human-logic solve without fallback."""
    rem = _remaining_budget(deadline)
    if rem <= 0.0:
        return None, None
    puzzle = _cages_to_puzzle(solution, cages)
    logical_res = solve_logically(
        puzzle,
        allow_fallback=False,
        timeout_seconds=min(rem, 1.5),
    )
    if not logical_res.solved:
        return DifficultyTier.DIABOLICAL, logical_res
    return _infer_logical_tier(logical_res), logical_res


def _try_merge_killer_cages(
    solution: tuple[int, ...],
    cages: list[list[int]],
    rng: random.Random,
    *,
    deadline: float,
) -> list[list[int]] | None:
    """Try merging two adjacent cages while preserving distinct digits and uniqueness."""
    cell_to_cid = {cell: cid for cid, grp in enumerate(cages) for cell in grp}
    pair_set: set[tuple[int, int]] = set()
    for cell in range(CELL_COUNT):
        cid_a = cell_to_cid[cell]
        for nb in _ORTHOGONAL_NEIGHBORS[cell]:
            cid_b = cell_to_cid[nb]
            if cid_a < cid_b:
                pair_set.add((cid_a, cid_b))

    pairs = list(pair_set)
    rng.shuffle(pairs)
    checked = 0
    for cid_a, cid_b in pairs:
        if checked >= 8 or _remaining_budget(deadline) <= 0.0:
            return None
        merged = cages[cid_a] + cages[cid_b]
        if len(merged) > _MAX_KILLER_CAGE_SIZE:
            continue
        if len({solution[idx] for idx in merged}) != len(merged):
            continue
        checked += 1
        candidate_cages = [
            merged if idx == cid_a else grp for idx, grp in enumerate(cages) if idx != cid_b
        ]
        puzzle = _cages_to_puzzle(solution, candidate_cages)
        rem = _remaining_budget(deadline)
        if rem <= 0.0:
            return None
        if count_solutions(puzzle, limit=2, timeout_seconds=min(rem, 0.35)).is_unique:
            return candidate_cages
    return None


def _try_split_killer_cage(
    cages: list[list[int]],
    rng: random.Random,
    *,
    preferred_cids: Sequence[int] = (),
) -> list[list[int]] | None:
    """Split a ``>=4``-cell cage into two contiguous ``>=2``-cell cages."""
    eligible = [cid for cid, grp in enumerate(cages) if len(grp) >= 4]
    if not eligible:
        return None
    preferred_set = set(preferred_cids)
    rng.shuffle(eligible)
    eligible.sort(key=lambda cid: 0 if cid in preferred_set else 1)

    for cid in eligible:
        split = _split_cage_contiguous(cages[cid], min_part_size=2, rng=rng)
        if split is not None:
            part1, part2 = split
            next_cages = [list(grp) for grp in cages]
            next_cages[cid] = part1
            next_cages.append(part2)
            return next_cages
    return None


def _attempt_killer_standard(
    solution: tuple[int, ...],
    *,
    target: DifficultyTier,
    rng: random.Random,
    deadline: float,
) -> SudokuPuzzle | None:
    """Construct a 0-given, 0-single-cell Killer puzzle targeting ``MEDIUM``..``DIABOLICAL``."""
    profile_map: dict[DifficultyTier, dict[int, float]] = {
        DifficultyTier.MEDIUM: {2: 0.55, 3: 0.45},
        DifficultyTier.HARD: {2: 0.35, 3: 0.45, 4: 0.20},
        DifficultyTier.EXPERT: {2: 0.28, 3: 0.42, 4: 0.25, 5: 0.05},
        DifficultyTier.DIABOLICAL: {2: 0.15, 3: 0.30, 4: 0.35, 5: 0.20},
    }
    initial = _partition_killer_cages(
        solution,
        rng,
        size_weights=profile_map[target],
        allow_singles=False,
    )
    if any(len(grp) < 2 for grp in initial):
        return None
    cages = _repair_killer_uniqueness(solution, initial, rng, deadline=deadline)
    if cages is None:
        return None

    target_rank = _TIER_ORDER[target]
    max_steering_steps = 6
    for _ in range(max_steering_steps):
        if _remaining_budget(deadline) <= 0.0:
            return None
        tier, logical_res = _evaluate_killer_tier(solution, cages, deadline=deadline)
        if tier is None:
            return None
        if tier is target:
            return _cages_to_puzzle(solution, cages)

        if _TIER_ORDER[tier] < target_rank:
            merged = _try_merge_killer_cages(solution, cages, rng, deadline=deadline)
            if merged is None:
                return None
            cages = merged
        else:
            preferred_cids: list[int] = []
            if logical_res is not None:
                if not logical_res.solved:
                    # Target >=4-cell cages that still contain unsolved cells when stalled.
                    unsolved_ranked = sorted(
                        (
                            sum(1 for idx in grp if logical_res.final_grid[idx] == 0),
                            cid,
                        )
                        for cid, grp in enumerate(cages)
                        if len(grp) >= 4
                    )
                    preferred_cids = [cid for empties, cid in reversed(unsolved_ranked) if empties]
                else:
                    for step in logical_res.steps:
                        if _TIER_ORDER[_TECHNIQUE_TIER[step.technique]] > target_rank:
                            preferred_cids.extend(step.highlight_cages)
                            break
            split_cages = _try_split_killer_cage(cages, rng, preferred_cids=preferred_cids)
            if split_cages is None:
                return None
            cages = split_cages

    return None


# ---------------------------------------------------------------------------
# Final verification helper and public generator entry points
# ---------------------------------------------------------------------------


def _verify_and_grade(
    candidate: SudokuPuzzle,
    solution: tuple[int, ...],
    *,
    expected_tier: DifficultyTier,
    deadline: float,
) -> GeneratedPuzzle | None:
    """Validate structure, uniqueness, solution match, and exact target tier."""
    rem = _remaining_budget(deadline)
    if rem <= 0.0:
        return None

    assert_valid_puzzle(candidate)
    if not is_valid_solution(candidate, solution):
        return None

    exact = count_solutions(candidate, limit=2, timeout_seconds=rem)
    if not exact.is_unique or exact.solution != solution:
        return None

    rem = _remaining_budget(deadline)
    if rem <= 0.0:
        return None

    try:
        report = grade_puzzle(candidate, timeout_seconds=rem)
    except SudokuEngineError:
        return None

    if report.tier is not expected_tier:
        return None

    return GeneratedPuzzle(puzzle=candidate, solution=solution, report=report)


def generate_classic_puzzle(
    difficulty: DifficultyTier = DifficultyTier.MEDIUM,
    *,
    symmetric: bool = True,
    seed: int | None = None,
    max_attempts: int = 40,
    timeout_seconds: float = 10.0,
) -> GeneratedPuzzle:
    """Generate a unique Classic 9x9 Sudoku puzzle matching ``difficulty``.

    Generates complete random valid Sudoku grids, digs clues (in 180-degree
    rotationally symmetric pairs when ``symmetric=True``), verifies exact
    solution uniqueness, and grades via :func:`sudoku_engine.grading.grade_puzzle`
    until ``report.tier == difficulty``.

    Args:
        difficulty: Target human difficulty tier (default ``DifficultyTier.MEDIUM``).
        symmetric: Whether clue positions preserve 180-degree rotational symmetry.
        seed: Optional integer seed for deterministic generation; defaults to
            ``secrets.SystemRandom()`` when ``None``.
        max_attempts: Maximum generation attempts before raising
            :class:`SolverTimeoutError` (must be ``>= 1``).
        timeout_seconds: Wall-clock budget in seconds before raising
            :class:`SolverTimeoutError` (must be ``> 0``).

    Returns:
        Immutable :class:`GeneratedPuzzle` containing the puzzle, unique solution,
        and verified :class:`DifficultyReport`.

    Raises:
        ValueError: If ``difficulty``, ``seed``, ``max_attempts``, or
            ``timeout_seconds`` are invalid.
        SolverTimeoutError: If ``max_attempts`` or ``timeout_seconds`` is
            exhausted without producing a puzzle at ``difficulty``.
    """
    _validate_generation_args(
        difficulty=difficulty,
        seed=seed,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
    )
    rng = _create_rng(seed)
    start_time = time.perf_counter()
    deadline = start_time + timeout_seconds

    for attempt in range(1, max_attempts + 1):
        if _remaining_budget(deadline) <= 0.0:
            break

        solution = _generate_complete_grid(rng)
        candidate: SudokuPuzzle | None
        if difficulty is DifficultyTier.EASY:
            candidate = _attempt_classic_easy(solution, symmetric=symmetric, rng=rng)
        elif difficulty in (DifficultyTier.MEDIUM, DifficultyTier.HARD):
            candidate = _attempt_classic_medium_or_hard(
                solution,
                target=difficulty,
                symmetric=symmetric,
                rng=rng,
                deadline=deadline,
            )
        elif difficulty is DifficultyTier.EXPERT:
            candidate = _attempt_classic_expert(
                solution,
                symmetric=symmetric,
                rng=rng,
                deadline=deadline,
            )
        else:
            candidate = _attempt_classic_diabolical(
                solution,
                symmetric=symmetric,
                rng=rng,
                deadline=deadline,
            )

        if candidate is None:
            continue

        verified = _verify_and_grade(
            candidate,
            solution,
            expected_tier=difficulty,
            deadline=deadline,
        )
        if verified is not None:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.info(
                "Generated %s %s puzzle in %d attempt(s) (score=%d, elapsed_ms=%.2f)",
                PuzzleVariant.CLASSIC.value,
                difficulty.value,
                attempt,
                verified.report.score,
                elapsed_ms,
                extra={
                    "event": "puzzle_generated",
                    "variant": PuzzleVariant.CLASSIC.value,
                    "difficulty": difficulty.value,
                    "symmetric": symmetric,
                    "attempts": attempt,
                    "score": verified.report.score,
                    "elapsed_ms": round(elapsed_ms, 3),
                },
            )
            return verified

    elapsed_ms = (time.perf_counter() - start_time) * 1000.0
    msg = (
        f"Failed to generate Classic {difficulty.value} puzzle within "
        f"{max_attempts} attempt(s) / {timeout_seconds:.3f}s (elapsed {elapsed_ms:.1f}ms)."
    )
    raise SolverTimeoutError(msg)


def generate_killer_puzzle(
    difficulty: DifficultyTier = DifficultyTier.MEDIUM,
    *,
    seed: int | None = None,
    max_attempts: int = 40,
    timeout_seconds: float = 15.0,
) -> GeneratedPuzzle:
    """Generate a unique full-coverage 0-given Killer Sudoku puzzle matching ``difficulty``.

    Partitions a random complete 9x9 solution grid into orthogonally contiguous
    distinct-digit cages covering all 81 cells and summing to ``405``, verifies
    structural invariants and exact solution uniqueness, and grades via
    :func:`sudoku_engine.grading.grade_puzzle` until ``report.tier == difficulty``.

    Args:
        difficulty: Target human difficulty tier (default ``DifficultyTier.MEDIUM``).
        seed: Optional integer seed for deterministic generation; defaults to
            ``secrets.SystemRandom()`` when ``None``.
        max_attempts: Maximum generation attempts before raising
            :class:`SolverTimeoutError` (must be ``>= 1``).
        timeout_seconds: Wall-clock budget in seconds before raising
            :class:`SolverTimeoutError` (must be ``> 0``).

    Returns:
        Immutable :class:`GeneratedPuzzle` containing the Killer puzzle, unique
        solution, and verified :class:`DifficultyReport`.

    Raises:
        ValueError: If ``difficulty``, ``seed``, ``max_attempts``, or
            ``timeout_seconds`` are invalid.
        SolverTimeoutError: If ``max_attempts`` or ``timeout_seconds`` is
            exhausted without producing a puzzle at ``difficulty``.
    """
    _validate_generation_args(
        difficulty=difficulty,
        seed=seed,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
    )
    rng = _create_rng(seed)
    start_time = time.perf_counter()
    deadline = start_time + timeout_seconds

    for attempt in range(1, max_attempts + 1):
        if _remaining_budget(deadline) <= 0.0:
            break

        solution = _generate_complete_grid(rng)
        candidate: SudokuPuzzle | None
        if difficulty is DifficultyTier.EASY:
            candidate = _attempt_killer_easy(solution, rng)
        else:
            candidate = _attempt_killer_standard(
                solution,
                target=difficulty,
                rng=rng,
                deadline=deadline,
            )

        if candidate is None:
            continue

        verified = _verify_and_grade(
            candidate,
            solution,
            expected_tier=difficulty,
            deadline=deadline,
        )
        if verified is not None:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.info(
                "Generated %s %s puzzle in %d attempt(s) (cages=%d, score=%d, elapsed_ms=%.2f)",
                PuzzleVariant.KILLER.value,
                difficulty.value,
                attempt,
                len(verified.puzzle.cages),
                verified.report.score,
                elapsed_ms,
                extra={
                    "event": "puzzle_generated",
                    "variant": PuzzleVariant.KILLER.value,
                    "difficulty": difficulty.value,
                    "cage_count": len(verified.puzzle.cages),
                    "attempts": attempt,
                    "score": verified.report.score,
                    "elapsed_ms": round(elapsed_ms, 3),
                },
            )
            return verified

    elapsed_ms = (time.perf_counter() - start_time) * 1000.0
    msg = (
        f"Failed to generate Killer {difficulty.value} puzzle within "
        f"{max_attempts} attempt(s) / {timeout_seconds:.3f}s (elapsed {elapsed_ms:.1f}ms)."
    )
    raise SolverTimeoutError(msg)
