"""Human-style logical Sudoku solver, step-by-step hint engine, and trace replayer.

Implements an ordered pipeline of Classic and Killer Sudoku logical deduction
techniques from easiest to hardest, emitting immutable ``SolveStep`` records
suitable for interactive hints, walkthrough playback, and difficulty grading.
"""

from __future__ import annotations

import itertools
import logging
import math
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from sudoku_engine.combinations import (
    digits_to_mask,
    get_cage_combination_masks,
    mask_to_digits,
)
from sudoku_engine.constraints import (
    ANTI_DIAGONAL,
    MAIN_DIAGONAL,
    VariantModifier,
    build_houses,
    build_peer_table,
)
from sudoku_engine.models import (
    ALL_DIGITS_MASK,
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    CandidateElimination,
    CellCoord,
    CellPlacement,
    PuzzleVariant,
    SolveStep,
    SudokuPuzzle,
    TechniqueName,
)
from sudoku_engine.solver import (
    BOX_CELLS,
    COL_CELLS,
    ROW_CELLS,
    VirtualCage,
    derive_rule_of_45_cages,
    solve_puzzle,
)
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "TECHNIQUE_WEIGHTS",
    "LogicalSolveResult",
    "get_next_hint",
    "replay_steps",
    "solve_logically",
]

logger = logging.getLogger(__name__)

TECHNIQUE_WEIGHTS: dict[TechniqueName, int] = {
    TechniqueName.SINGLE_CELL_CAGE: 1,
    TechniqueName.NAKED_SINGLE: 2,
    TechniqueName.CAGE_LAST_CELL: 3,
    TechniqueName.HIDDEN_SINGLE: 4,
    TechniqueName.UNIQUE_CAGE_COMBINATION: 6,
    TechniqueName.RULE_OF_45: 8,
    TechniqueName.CAGE_COMBINATION_PRUNING: 10,
    TechniqueName.POINTING_PAIR: 12,
    TechniqueName.BOX_LINE_REDUCTION: 14,
    TechniqueName.NAKED_PAIR: 18,
    TechniqueName.NAKED_TRIPLE: 22,
    TechniqueName.HIDDEN_PAIR: 26,
    TechniqueName.HIDDEN_TRIPLE: 30,
    TechniqueName.CAGE_SPLITTING: 36,
    TechniqueName.NAKED_CAGE_SUBSET: 36,
    TechniqueName.X_WING: 45,
    TechniqueName.FALLBACK_SEARCH: 80,
}

_BIT_TO_DIGIT: Final[dict[int, int]] = {
    1 << (digit - 1): digit for digit in range(1, BOARD_SIZE + 1)
}
_MASK_SUM: Final[tuple[int, ...]] = tuple(
    sum(digit for digit in range(1, BOARD_SIZE + 1) if mask & (1 << (digit - 1)))
    for mask in range(ALL_DIGITS_MASK + 1)
)
_CELL_BOX: Final[tuple[int, ...]] = tuple(
    ((idx // BOARD_SIZE) // BOX_SIZE) * BOX_SIZE + ((idx % BOARD_SIZE) // BOX_SIZE)
    for idx in range(CELL_COUNT)
)
_ROW_SETS: Final[tuple[frozenset[int], ...]] = tuple(frozenset(cells) for cells in ROW_CELLS)
_COL_SETS: Final[tuple[frozenset[int], ...]] = tuple(frozenset(cells) for cells in COL_CELLS)
_BOX_SETS: Final[tuple[frozenset[int], ...]] = tuple(frozenset(cells) for cells in BOX_CELLS)
_NAMED_HOUSES: Final[tuple[tuple[str, tuple[int, ...]], ...]] = (
    tuple((f"row {idx + 1}", ROW_CELLS[idx]) for idx in range(BOARD_SIZE))
    + tuple((f"column {idx + 1}", COL_CELLS[idx]) for idx in range(BOARD_SIZE))
    + tuple((f"box {idx + 1}", BOX_CELLS[idx]) for idx in range(BOARD_SIZE))
)
_NAMED_LINES: Final[tuple[tuple[str, tuple[int, ...], frozenset[int]], ...]] = tuple(
    (f"row {idx + 1}", ROW_CELLS[idx], _ROW_SETS[idx]) for idx in range(BOARD_SIZE)
) + tuple((f"column {idx + 1}", COL_CELLS[idx], _COL_SETS[idx]) for idx in range(BOARD_SIZE))
_MAX_RULE45_COMBO_SIZE: Final[int] = 4
_MAX_CAGE_SUBSET_SIZE: Final[int] = 4
_MAX_SPLIT_CAND_PRODUCT: Final[int] = 16


@dataclass(frozen=True, slots=True)
class LogicalSolveResult:
    """Outcome of a human-style logical solve run.

    Attributes:
        solved: ``True`` if every cell on the board was filled with a valid digit.
        final_grid: 81-element row-major tuple of digits (``0`` for any unfilled cell).
        steps: Ordered tuple of immutable ``SolveStep`` deductions applied.
        used_backtracking: ``True`` if at least one ``FALLBACK_SEARCH`` step was required.
        elapsed_ms: Wall-clock runtime of the logical solve in milliseconds.
    """

    solved: bool
    final_grid: tuple[int, ...]
    steps: tuple[SolveStep, ...]
    used_backtracking: bool
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class _CageInfo:
    """Precomputed index-based metadata for a single Killer Sudoku cage.

    Attributes:
        index: Zero-based index of the cage within ``SudokuPuzzle.cages``.
        cells: Ascending tuple of flat cell indices (``0..80``).
        cell_set: Frozenset of flat cell indices for fast membership checks.
        target_sum: Required sum of distinct digits inside the cage.
    """

    index: int
    cells: tuple[int, ...]
    cell_set: frozenset[int]
    target_sum: int


@dataclass(slots=True)
class _SolverState:
    """Mutable working board state maintained during logical solving and replay.

    Attributes:
        puzzle: Source immutable ``SudokuPuzzle`` definition.
        grid: Working 81-cell grid (``0`` for empty, ``1..9`` for placed).
        candidates: Working 81-element list of 9-bit candidate masks (``0`` if placed).
        peers: 81-element peer lookup table combining classic and modifier peers.
        named_houses: Active ``(house_name, cells)`` pairs (27 classic plus modifier houses).
        cages: Precomputed cage metadata tuples.
        cell_to_cage: Mapping from cell index ``0..80`` to cage index or ``None``.
        virtual_cages: Derived Rule-of-45 virtual cages distinct from real cages.
        virtual_cage_real_cages: Real cage indices overlapping each virtual cage.
    """

    puzzle: SudokuPuzzle
    grid: list[int]
    candidates: list[int]
    peers: tuple[tuple[int, ...], ...]
    named_houses: tuple[tuple[str, tuple[int, ...]], ...]
    cages: tuple[_CageInfo, ...]
    cell_to_cage: tuple[int | None, ...]
    virtual_cages: tuple[VirtualCage, ...]
    virtual_cage_real_cages: tuple[tuple[int, ...], ...]


def _build_named_houses(
    modifiers: Iterable[VariantModifier],
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """Build ``(house_name, cells)`` pairs for all active 9-cell houses."""
    houses = build_houses(modifiers)
    if len(houses) == len(_NAMED_HOUSES):
        return _NAMED_HOUSES
    extra_named: list[tuple[str, tuple[int, ...]]] = []
    for extra_idx, house in enumerate(houses[len(_NAMED_HOUSES) :], start=1):
        if house == MAIN_DIAGONAL:
            name = "main diagonal"
        elif house == ANTI_DIAGONAL:
            name = "anti-diagonal"
        else:
            name = f"extra house {extra_idx}"
        extra_named.append((name, house))
    return _NAMED_HOUSES + tuple(extra_named)


def _format_cell(cell_idx: int) -> str:
    """Format a flat cell index as a 1-indexed coordinate label (e.g. ``R1C1``)."""
    return CellCoord.from_index(cell_idx).label


def _format_cells(cell_indices: Iterable[int]) -> str:
    """Format a collection of flat cell indices as sorted comma-separated labels."""
    return ", ".join(_format_cell(idx) for idx in sorted(set(cell_indices)))


def _format_digits(digits: Iterable[int]) -> str:
    """Format a collection of digits as a sorted comma-separated list."""
    return ", ".join(str(digit) for digit in sorted(set(digits)))


def _coords_from_indices(cell_indices: Iterable[int]) -> tuple[CellCoord, ...]:
    """Convert flat cell indices to a sorted, deduplicated tuple of ``CellCoord``."""
    return tuple(CellCoord.from_index(idx) for idx in sorted(set(cell_indices)))


def _build_state(puzzle: SudokuPuzzle) -> _SolverState:
    """Initialize working grid, peer/cage candidates, and virtual cages from ``puzzle``.

    Args:
        puzzle: Validated ``SudokuPuzzle`` instance.

    Returns:
        Fresh ``_SolverState`` with direct peer and cage-given distinctness applied.
    """
    grid = list(puzzle.grid)
    candidates = [0 if value != 0 else ALL_DIGITS_MASK for value in grid]
    peers = build_peer_table(puzzle.modifiers)
    named_houses = _build_named_houses(puzzle.modifiers)

    cages_list: list[_CageInfo] = []
    cell_to_cage_list: list[int | None] = [None] * CELL_COUNT
    real_cage_cell_sets: set[frozenset[int]] = set()

    if puzzle.variant is PuzzleVariant.KILLER and puzzle.cages:
        for cage_idx, cage in enumerate(puzzle.cages):
            indices = tuple(sorted(cell.index for cell in cage.cells))
            cell_set = frozenset(indices)
            cages_list.append(
                _CageInfo(
                    index=cage_idx,
                    cells=indices,
                    cell_set=cell_set,
                    target_sum=cage.target_sum,
                )
            )
            real_cage_cell_sets.add(cell_set)
            for cell_idx in indices:
                cell_to_cage_list[cell_idx] = cage_idx

    cages = tuple(cages_list)
    cell_to_cage = tuple(cell_to_cage_list)

    for idx, digit in enumerate(grid):
        if digit == 0:
            continue
        bit = 1 << (digit - 1)
        for peer in peers[idx]:
            if grid[peer] == 0:
                candidates[peer] &= ~bit
        owner_cage_idx = cell_to_cage[idx]
        if owner_cage_idx is not None:
            for mate in cages[owner_cage_idx].cells:
                if mate != idx and grid[mate] == 0:
                    candidates[mate] &= ~bit

    virtual_cages_list: list[VirtualCage] = []
    virtual_real_cages_list: list[tuple[int, ...]] = []
    if puzzle.variant is PuzzleVariant.KILLER and puzzle.cages:
        for vc in derive_rule_of_45_cages(puzzle.cages):
            vc_set = frozenset(vc.cells)
            if vc_set in real_cage_cell_sets:
                continue
            overlapping_set: set[int] = set()
            for cell_idx in vc.cells:
                owner = cell_to_cage[cell_idx]
                if owner is not None:
                    overlapping_set.add(owner)
            virtual_cages_list.append(vc)
            virtual_real_cages_list.append(tuple(sorted(overlapping_set)))

    return _SolverState(
        puzzle=puzzle,
        grid=grid,
        candidates=candidates,
        peers=peers,
        named_houses=named_houses,
        cages=cages,
        cell_to_cage=cell_to_cage,
        virtual_cages=tuple(virtual_cages_list),
        virtual_cage_real_cages=tuple(virtual_real_cages_list),
    )


def _has_contradiction(state: _SolverState) -> bool:
    """Return ``True`` if any empty cell currently has zero remaining candidates."""
    return any(state.grid[idx] == 0 and state.candidates[idx] == 0 for idx in range(CELL_COUNT))


def _is_placement_consistent(state: _SolverState, cell_idx: int, digit: int) -> bool:
    """Return whether placing ``digit`` at ``cell_idx`` preserves local consistency.

    Checks that ``cell_idx`` is empty, ``digit`` is a current candidate, no peer
    (classic or variant modifier) or Killer cage mate already holds ``digit``,
    cage sum bounds and remaining combinations stay feasible, and no empty
    peer/cage-mate loses its last candidate.

    Args:
        state: Current mutable solver state.
        cell_idx: Flat index ``0..80`` of the target cell.
        digit: Candidate digit in ``1..9``.

    Returns:
        ``True`` if the placement is locally consistent; ``False`` otherwise.
    """
    if state.grid[cell_idx] != 0 or not (1 <= digit <= BOARD_SIZE):
        return False
    bit = 1 << (digit - 1)
    if (state.candidates[cell_idx] & bit) == 0:
        return False

    for peer in state.peers[cell_idx]:
        if state.grid[peer] == digit:
            return False
        if state.grid[peer] == 0 and (state.candidates[peer] & ~bit) == 0:
            return False

    cage_idx = state.cell_to_cage[cell_idx]
    if cage_idx is not None:
        cage = state.cages[cage_idx]
        placed_sum = digit
        placed_mask = bit
        rem_empty = 0
        for mate in cage.cells:
            if mate == cell_idx:
                continue
            val = state.grid[mate]
            if val != 0:
                if val == digit:
                    return False
                placed_sum += val
                placed_mask |= 1 << (val - 1)
            else:
                rem_empty += 1
                if (state.candidates[mate] & ~bit) == 0:
                    return False
        if placed_sum > cage.target_sum:
            return False
        rem_sum = cage.target_sum - placed_sum
        if rem_empty == 0:
            if rem_sum != 0:
                return False
        elif not get_cage_combination_masks(rem_empty, rem_sum, forbidden_mask=placed_mask):
            return False

    return True


def _apply_placement(state: _SolverState, cell_idx: int, digit: int) -> None:
    """Commit ``digit`` at ``cell_idx`` and clear ``digit`` from peers and cage mates."""
    bit = 1 << (digit - 1)
    state.grid[cell_idx] = digit
    state.candidates[cell_idx] = 0
    for peer in state.peers[cell_idx]:
        if state.grid[peer] == 0:
            state.candidates[peer] &= ~bit
    cage_idx = state.cell_to_cage[cell_idx]
    if cage_idx is not None:
        for mate in state.cages[cage_idx].cells:
            if mate != cell_idx and state.grid[mate] == 0:
                state.candidates[mate] &= ~bit


def _apply_step(state: _SolverState, step: SolveStep) -> None:
    """Apply all placements and eliminations in ``step`` to ``state`` in place."""
    for placement in step.placements:
        _apply_placement(state, placement.coord.index, placement.digit)
    for elimination in step.eliminations:
        idx = elimination.coord.index
        for digit in elimination.digits:
            state.candidates[idx] &= ~(1 << (digit - 1))


def _make_placement_step(
    technique: TechniqueName,
    cell_idx: int,
    digit: int,
    *,
    highlight_cells: Iterable[int],
    highlight_cages: Iterable[int],
    explanation: str,
) -> SolveStep:
    """Construct an immutable placement ``SolveStep`` with canonical ordering."""
    return SolveStep(
        technique=technique,
        difficulty_weight=TECHNIQUE_WEIGHTS[technique],
        placements=(CellPlacement(coord=CellCoord.from_index(cell_idx), digit=digit),),
        eliminations=(),
        highlight_cells=_coords_from_indices(highlight_cells),
        highlight_cages=tuple(sorted(set(highlight_cages))),
        explanation=explanation,
    )


def _make_elimination_step(
    technique: TechniqueName,
    elim_by_cell: dict[int, int],
    *,
    highlight_cells: Iterable[int],
    highlight_cages: Iterable[int],
    explanation: str,
) -> SolveStep:
    """Construct an immutable elimination ``SolveStep`` sorted by cell index."""
    eliminations = tuple(
        CandidateElimination(
            coord=CellCoord.from_index(cell_idx),
            digits=mask_to_digits(mask),
        )
        for cell_idx, mask in sorted(elim_by_cell.items())
        if mask != 0
    )
    return SolveStep(
        technique=technique,
        difficulty_weight=TECHNIQUE_WEIGHTS[technique],
        placements=(),
        eliminations=eliminations,
        highlight_cells=_coords_from_indices(highlight_cells),
        highlight_cages=tuple(sorted(set(highlight_cages))),
        explanation=explanation,
    )


def _collect_safe_eliminations(
    state: _SolverState,
    raw_elims: dict[int, int],
) -> dict[int, int] | None:
    """Validate and filter candidate eliminations so no empty cell loses all candidates.

    Args:
        state: Current solver state.
        raw_elims: Mapping from flat cell index to candidate bitmask to remove.

    Returns:
        Filtered mapping containing only non-zero removals, or ``None`` if any
        elimination would wipe out all candidates of a cell (indicating contradiction).
    """
    filtered: dict[int, int] = {}
    for cell_idx, mask in raw_elims.items():
        if state.grid[cell_idx] != 0:
            continue
        actual = state.candidates[cell_idx] & mask
        if actual == 0:
            continue
        if (state.candidates[cell_idx] & ~actual) == 0:
            return None
        filtered[cell_idx] = actual
    return filtered


def _feasible_subset_masks(cells: Sequence[int], candidates: Sequence[int]) -> tuple[int, ...]:
    """Return all distinct-digit 9-bit masks assignable to ``cells`` from ``candidates``.

    Args:
        cells: Sequence of empty cell indices forming a subset inside a cage.
        candidates: Working 81-element candidate mask sequence.

    Returns:
        Sorted tuple of achievable 9-bit digit masks (empty if unsatisfiable).
    """
    current_masks: set[int] = {0}
    for cell_idx in cells:
        cell_cand = candidates[cell_idx]
        if cell_cand == 0:
            return ()
        next_masks: set[int] = set()
        remaining = cell_cand
        while remaining:
            bit = remaining & -remaining
            remaining ^= bit
            for used_mask in current_masks:
                if (used_mask & bit) == 0:
                    next_masks.add(used_mask | bit)
        if not next_masks:
            return ()
        current_masks = next_masks
    return tuple(sorted(current_masks))


# ---------------------------------------------------------------------------
# Individual technique detectors (ordered easiest -> hardest)
# ---------------------------------------------------------------------------


def _find_single_cell_cage(state: _SolverState) -> SolveStep | None:
    """Detect a Killer single-cell cage direct placement."""
    for cage in state.cages:
        if len(cage.cells) != 1:
            continue
        cell_idx = cage.cells[0]
        if state.grid[cell_idx] != 0:
            continue
        digit = cage.target_sum
        if not _is_placement_consistent(state, cell_idx, digit):
            continue
        label = _format_cell(cell_idx)
        return _make_placement_step(
            TechniqueName.SINGLE_CELL_CAGE,
            cell_idx,
            digit,
            highlight_cells=(cell_idx,),
            highlight_cages=(cage.index,),
            explanation=f"Single-cell cage at {label} has target sum {digit}, placing {digit}.",
        )
    return None


def _find_naked_single(state: _SolverState) -> SolveStep | None:
    """Detect the first empty cell with exactly one remaining candidate."""
    for cell_idx in range(CELL_COUNT):
        if state.grid[cell_idx] != 0:
            continue
        cand_mask = state.candidates[cell_idx]
        if cand_mask.bit_count() != 1:
            continue
        digit = _BIT_TO_DIGIT[cand_mask]
        if not _is_placement_consistent(state, cell_idx, digit):
            continue
        cage_idx = state.cell_to_cage[cell_idx]
        label = _format_cell(cell_idx)
        return _make_placement_step(
            TechniqueName.NAKED_SINGLE,
            cell_idx,
            digit,
            highlight_cells=(cell_idx,),
            highlight_cages=(cage_idx,) if cage_idx is not None else (),
            explanation=f"Naked single at {label}: {digit} is the only remaining candidate.",
        )
    return None


def _find_cage_last_cell(state: _SolverState) -> SolveStep | None:
    """Detect a Killer cage with a single remaining empty cell forced by its sum."""
    for cage in state.cages:
        if len(cage.cells) < 2:
            continue
        empty_cells = [idx for idx in cage.cells if state.grid[idx] == 0]
        if len(empty_cells) != 1:
            continue
        cell_idx = empty_cells[0]
        placed_sum = sum(state.grid[idx] for idx in cage.cells if state.grid[idx] != 0)
        digit = cage.target_sum - placed_sum
        if not _is_placement_consistent(state, cell_idx, digit):
            continue
        label = _format_cell(cell_idx)
        return _make_placement_step(
            TechniqueName.CAGE_LAST_CELL,
            cell_idx,
            digit,
            highlight_cells=cage.cells,
            highlight_cages=(cage.index,),
            explanation=(
                f"Cage last cell at {label}: cage sum {cage.target_sum} minus placed sum "
                f"{placed_sum} leaves {digit}."
            ),
        )
    return None


def _find_hidden_single(state: _SolverState) -> SolveStep | None:
    """Detect a digit that can occupy only one empty cell within an active house."""
    for house_name, house_cells in state.named_houses:
        placed_mask = 0
        for cell_idx in house_cells:
            val = state.grid[cell_idx]
            if val != 0:
                placed_mask |= 1 << (val - 1)
        for digit in range(1, BOARD_SIZE + 1):
            bit = 1 << (digit - 1)
            if placed_mask & bit:
                continue
            matching = [
                cell_idx
                for cell_idx in house_cells
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if len(matching) != 1:
                continue
            cell_idx = matching[0]
            if not _is_placement_consistent(state, cell_idx, digit):
                continue
            cage_idx = state.cell_to_cage[cell_idx]
            label = _format_cell(cell_idx)
            return _make_placement_step(
                TechniqueName.HIDDEN_SINGLE,
                cell_idx,
                digit,
                highlight_cells=(cell_idx,),
                highlight_cages=(cage_idx,) if cage_idx is not None else (),
                explanation=(
                    f"Hidden single in {house_name}: {digit} can only be placed at {label}."
                ),
            )
    return None


def _find_unique_cage_combination(state: _SolverState) -> SolveStep | None:
    """Detect a Killer cage whose remaining sum admits exactly one digit combination."""
    for cage in state.cages:
        empty_cells = [idx for idx in cage.cells if state.grid[idx] == 0]
        if len(empty_cells) < 2:
            continue
        placed_digits = [state.grid[idx] for idx in cage.cells if state.grid[idx] != 0]
        rem_sum = cage.target_sum - sum(placed_digits)
        placed_mask = digits_to_mask(placed_digits)
        combos = get_cage_combination_masks(len(empty_cells), rem_sum, forbidden_mask=placed_mask)
        if len(combos) != 1:
            continue
        allowed_mask = combos[0]
        raw_elims = {idx: state.candidates[idx] & ~allowed_mask for idx in empty_cells}
        elims = _collect_safe_eliminations(state, raw_elims)
        if not elims:
            continue
        allowed_str = _format_digits(mask_to_digits(allowed_mask))
        cells_str = _format_cells(empty_cells)
        return _make_elimination_step(
            TechniqueName.UNIQUE_CAGE_COMBINATION,
            elims,
            highlight_cells=cage.cells,
            highlight_cages=(cage.index,),
            explanation=(
                f"Unique cage combination for sum {rem_sum} across {len(empty_cells)} cells "
                f"({cells_str}): only {{{allowed_str}}} is valid, restricting candidates."
            ),
        )
    return None


def _find_rule_of_45(state: _SolverState) -> SolveStep | None:
    """Detect Rule-of-45 innie/outie direct placements and 2-4 cell combination restrictions."""
    if not state.virtual_cages:
        return None

    # Pass 1: single innie/outie direct placements (easiest Rule-of-45 deductions).
    for vc, real_cages in zip(state.virtual_cages, state.virtual_cage_real_cages, strict=True):
        empty_cells = [idx for idx in vc.cells if state.grid[idx] == 0]
        if len(empty_cells) != 1:
            continue
        cell_idx = empty_cells[0]
        placed_sum = sum(state.grid[idx] for idx in vc.cells if state.grid[idx] != 0)
        digit = vc.target_sum - placed_sum
        if not _is_placement_consistent(state, cell_idx, digit):
            continue
        label = _format_cell(cell_idx)
        return _make_placement_step(
            TechniqueName.RULE_OF_45,
            cell_idx,
            digit,
            highlight_cells=vc.cells,
            highlight_cages=real_cages,
            explanation=(
                f"Rule of 45 ({vc.source}): remaining cell {label} must be {digit} "
                f"to satisfy sum {vc.target_sum}."
            ),
        )

    # Pass 2: 2-4 cell distinct innie/outie virtual cage combination restrictions.
    for vc, real_cages in zip(state.virtual_cages, state.virtual_cage_real_cages, strict=True):
        if not vc.is_distinct:
            continue
        empty_cells = [idx for idx in vc.cells if state.grid[idx] == 0]
        if not (2 <= len(empty_cells) <= _MAX_RULE45_COMBO_SIZE):
            continue
        placed_digits = [state.grid[idx] for idx in vc.cells if state.grid[idx] != 0]
        rem_sum = vc.target_sum - sum(placed_digits)
        placed_mask = digits_to_mask(placed_digits)
        combos = get_cage_combination_masks(len(empty_cells), rem_sum, forbidden_mask=placed_mask)
        if not combos:
            continue

        union_mask = 0
        for cell_idx in empty_cells:
            union_mask |= state.candidates[cell_idx]

        allowed_mask = 0
        for combo in combos:
            if (combo & union_mask) == combo and all(
                (state.candidates[cell_idx] & combo) != 0 for cell_idx in empty_cells
            ):
                allowed_mask |= combo
        if allowed_mask == 0:
            continue

        raw_elims = {idx: state.candidates[idx] & ~allowed_mask for idx in empty_cells}
        elims = _collect_safe_eliminations(state, raw_elims)
        if not elims:
            continue

        allowed_str = _format_digits(mask_to_digits(allowed_mask))
        cells_str = _format_cells(empty_cells)
        return _make_elimination_step(
            TechniqueName.RULE_OF_45,
            elims,
            highlight_cells=vc.cells,
            highlight_cages=real_cages,
            explanation=(
                f"Rule of 45 ({vc.source}): distinct cells {cells_str} must sum to {rem_sum}, "
                f"restricting candidates to {{{allowed_str}}}."
            ),
        )

    return None


def _find_cage_combination_pruning(state: _SolverState) -> SolveStep | None:
    """Prune Killer cage candidates against the union of feasible remaining combinations."""
    for cage in state.cages:
        empty_cells = [idx for idx in cage.cells if state.grid[idx] == 0]
        if len(empty_cells) < 2:
            continue
        placed_digits = [state.grid[idx] for idx in cage.cells if state.grid[idx] != 0]
        rem_sum = cage.target_sum - sum(placed_digits)
        placed_mask = digits_to_mask(placed_digits)
        base_combos = get_cage_combination_masks(
            len(empty_cells), rem_sum, forbidden_mask=placed_mask
        )
        if not base_combos:
            continue

        union_mask = 0
        for cell_idx in empty_cells:
            union_mask |= state.candidates[cell_idx]

        allowed_mask = 0
        for combo in base_combos:
            if (combo & union_mask) == combo and all(
                (state.candidates[cell_idx] & combo) != 0 for cell_idx in empty_cells
            ):
                allowed_mask |= combo
        if allowed_mask == 0:
            continue

        raw_elims = {idx: state.candidates[idx] & ~allowed_mask for idx in empty_cells}
        elims = _collect_safe_eliminations(state, raw_elims)
        if not elims:
            continue

        allowed_str = _format_digits(mask_to_digits(allowed_mask))
        cells_str = _format_cells(empty_cells)
        return _make_elimination_step(
            TechniqueName.CAGE_COMBINATION_PRUNING,
            elims,
            highlight_cells=cage.cells,
            highlight_cages=(cage.index,),
            explanation=(
                f"Cage combination pruning on cage ({cells_str}, sum {cage.target_sum}): "
                f"feasible combinations restrict candidates to {{{allowed_str}}}."
            ),
        )
    return None


def _find_pointing_pair(state: _SolverState) -> SolveStep | None:
    """Detect Locked Candidates Type 1 (box candidates confined to a single row or column)."""
    for box_idx in range(BOARD_SIZE):
        box_cells = BOX_CELLS[box_idx]
        box_set = _BOX_SETS[box_idx]
        for digit in range(1, BOARD_SIZE + 1):
            bit = 1 << (digit - 1)
            matching = [
                cell_idx
                for cell_idx in box_cells
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if not (2 <= len(matching) <= BOX_SIZE):
                continue

            rows = {cell_idx // BOARD_SIZE for cell_idx in matching}
            if len(rows) == 1:
                row_idx = next(iter(rows))
                raw_elims = {
                    cell_idx: bit
                    for cell_idx in ROW_CELLS[row_idx]
                    if cell_idx not in box_set
                    and state.grid[cell_idx] == 0
                    and (state.candidates[cell_idx] & bit) != 0
                }
                elims = _collect_safe_eliminations(state, raw_elims)
                if elims:
                    kind = "pair" if len(matching) == 2 else "triple"
                    cells_str = _format_cells(matching)
                    return _make_elimination_step(
                        TechniqueName.POINTING_PAIR,
                        elims,
                        highlight_cells=matching,
                        highlight_cages=(),
                        explanation=(
                            f"Pointing {kind} of {digit} in box {box_idx + 1} ({cells_str}) "
                            f"eliminates {digit} from the rest of row {row_idx + 1}."
                        ),
                    )

            cols = {cell_idx % BOARD_SIZE for cell_idx in matching}
            if len(cols) == 1:
                col_idx = next(iter(cols))
                raw_elims = {
                    cell_idx: bit
                    for cell_idx in COL_CELLS[col_idx]
                    if cell_idx not in box_set
                    and state.grid[cell_idx] == 0
                    and (state.candidates[cell_idx] & bit) != 0
                }
                elims = _collect_safe_eliminations(state, raw_elims)
                if elims:
                    kind = "pair" if len(matching) == 2 else "triple"
                    cells_str = _format_cells(matching)
                    return _make_elimination_step(
                        TechniqueName.POINTING_PAIR,
                        elims,
                        highlight_cells=matching,
                        highlight_cages=(),
                        explanation=(
                            f"Pointing {kind} of {digit} in box {box_idx + 1} ({cells_str}) "
                            f"eliminates {digit} from the rest of column {col_idx + 1}."
                        ),
                    )
    return None


def _find_box_line_reduction(state: _SolverState) -> SolveStep | None:
    """Detect Locked Candidates Type 2 (row/column candidates confined to a single box)."""
    for line_name, line_cells, line_set in _NAMED_LINES:
        for digit in range(1, BOARD_SIZE + 1):
            bit = 1 << (digit - 1)
            matching = [
                cell_idx
                for cell_idx in line_cells
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if not (2 <= len(matching) <= BOX_SIZE):
                continue
            boxes = {_CELL_BOX[cell_idx] for cell_idx in matching}
            if len(boxes) != 1:
                continue
            box_idx = next(iter(boxes))
            raw_elims = {
                cell_idx: bit
                for cell_idx in BOX_CELLS[box_idx]
                if cell_idx not in line_set
                and state.grid[cell_idx] == 0
                and (state.candidates[cell_idx] & bit) != 0
            }
            elims = _collect_safe_eliminations(state, raw_elims)
            if elims:
                cells_str = _format_cells(matching)
                return _make_elimination_step(
                    TechniqueName.BOX_LINE_REDUCTION,
                    elims,
                    highlight_cells=matching,
                    highlight_cages=(),
                    explanation=(
                        f"Box-line reduction of {digit} in {line_name} ({cells_str}) confined "
                        f"to box {box_idx + 1} eliminates {digit} from the rest of "
                        f"box {box_idx + 1}."
                    ),
                )
    return None


def _find_naked_subset(state: _SolverState, size: int) -> SolveStep | None:
    """Detect a naked pair (``size=2``) or naked triple (``size=3``) in any active house."""
    technique = TechniqueName.NAKED_PAIR if size == 2 else TechniqueName.NAKED_TRIPLE
    subset_label = "pair" if size == 2 else "triple"

    for house_name, house_cells in state.named_houses:
        eligible = [
            cell_idx
            for cell_idx in house_cells
            if state.grid[cell_idx] == 0 and 2 <= state.candidates[cell_idx].bit_count() <= size
        ]
        if len(eligible) < size:
            continue
        for subset in itertools.combinations(eligible, size):
            union_mask = 0
            for cell_idx in subset:
                union_mask |= state.candidates[cell_idx]
            if union_mask.bit_count() != size:
                continue
            subset_set = set(subset)
            raw_elims = {
                cell_idx: state.candidates[cell_idx] & union_mask
                for cell_idx in house_cells
                if cell_idx not in subset_set and state.grid[cell_idx] == 0
            }
            elims = _collect_safe_eliminations(state, raw_elims)
            if elims:
                digits_str = _format_digits(mask_to_digits(union_mask))
                cells_str = _format_cells(subset)
                return _make_elimination_step(
                    technique,
                    elims,
                    highlight_cells=subset,
                    highlight_cages=(),
                    explanation=(
                        f"Naked {subset_label} {{{digits_str}}} in {house_name} ({cells_str}) "
                        f"eliminates {{{digits_str}}} from other cells in {house_name}."
                    ),
                )
    return None


def _find_hidden_subset(state: _SolverState, size: int) -> SolveStep | None:
    """Detect a hidden pair (``size=2``) or hidden triple (``size=3``) in any active house."""
    technique = TechniqueName.HIDDEN_PAIR if size == 2 else TechniqueName.HIDDEN_TRIPLE
    subset_label = "pair" if size == 2 else "triple"

    for house_name, house_cells in state.named_houses:
        digit_positions: dict[int, list[int]] = {}
        for digit in range(1, BOARD_SIZE + 1):
            bit = 1 << (digit - 1)
            positions = [
                cell_idx
                for cell_idx in house_cells
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if 2 <= len(positions) <= size:
                digit_positions[digit] = positions

        if len(digit_positions) < size:
            continue
        for digit_subset in itertools.combinations(sorted(digit_positions), size):
            cell_union = sorted(
                {cell_idx for digit in digit_subset for cell_idx in digit_positions[digit]}
            )
            if len(cell_union) != size:
                continue
            keep_mask = digits_to_mask(digit_subset)
            raw_elims = {
                cell_idx: state.candidates[cell_idx] & ~keep_mask for cell_idx in cell_union
            }
            elims = _collect_safe_eliminations(state, raw_elims)
            if elims:
                digits_str = _format_digits(digit_subset)
                cells_str = _format_cells(cell_union)
                return _make_elimination_step(
                    technique,
                    elims,
                    highlight_cells=cell_union,
                    highlight_cages=(),
                    explanation=(
                        f"Hidden {subset_label} {{{digits_str}}} in {house_name} ({cells_str}) "
                        f"removes all other candidates from those cells."
                    ),
                )
    return None


def _find_naked_cage_subset(state: _SolverState) -> SolveStep | None:
    """Detect a naked subset inside a Killer cage eliminating from cage and shared houses."""
    for cage in state.cages:
        empty_cells = [idx for idx in cage.cells if state.grid[idx] == 0]
        if len(empty_cells) < 2:
            continue
        max_size = min(_MAX_CAGE_SUBSET_SIZE, len(empty_cells))
        for size in range(2, max_size + 1):
            eligible = [
                cell_idx
                for cell_idx in empty_cells
                if 2 <= state.candidates[cell_idx].bit_count() <= size
            ]
            if len(eligible) < size:
                continue
            for subset in itertools.combinations(eligible, size):
                union_mask = 0
                for cell_idx in subset:
                    union_mask |= state.candidates[cell_idx]
                if union_mask.bit_count() != size:
                    continue
                subset_set = set(subset)
                target_cells: set[int] = {idx for idx in empty_cells if idx not in subset_set}

                rows = {idx // BOARD_SIZE for idx in subset}
                if len(rows) == 1:
                    row_idx = next(iter(rows))
                    target_cells.update(
                        idx
                        for idx in ROW_CELLS[row_idx]
                        if idx not in subset_set and state.grid[idx] == 0
                    )

                cols = {idx % BOARD_SIZE for idx in subset}
                if len(cols) == 1:
                    col_idx = next(iter(cols))
                    target_cells.update(
                        idx
                        for idx in COL_CELLS[col_idx]
                        if idx not in subset_set and state.grid[idx] == 0
                    )

                boxes = {_CELL_BOX[idx] for idx in subset}
                if len(boxes) == 1:
                    box_idx = next(iter(boxes))
                    target_cells.update(
                        idx
                        for idx in BOX_CELLS[box_idx]
                        if idx not in subset_set and state.grid[idx] == 0
                    )

                for _house_name, house_cells in state.named_houses[len(_NAMED_HOUSES) :]:
                    if subset_set.issubset(house_cells):
                        target_cells.update(
                            idx
                            for idx in house_cells
                            if idx not in subset_set and state.grid[idx] == 0
                        )

                raw_elims = {
                    cell_idx: state.candidates[cell_idx] & union_mask for cell_idx in target_cells
                }
                elims = _collect_safe_eliminations(state, raw_elims)
                if elims:
                    digits_str = _format_digits(mask_to_digits(union_mask))
                    cells_str = _format_cells(subset)
                    return _make_elimination_step(
                        TechniqueName.NAKED_CAGE_SUBSET,
                        elims,
                        highlight_cells=subset,
                        highlight_cages=(cage.index,),
                        explanation=(
                            f"Naked cage subset {{{digits_str}}} in {cells_str} of cage "
                            f"(sum {cage.target_sum}) eliminates {{{digits_str}}} from remaining "
                            f"cage and shared-house cells."
                        ),
                    )
    return None


def _evaluate_candidate_cage_split(
    state: _SolverState,
    cage: _CageInfo,
    empty_cells: Sequence[int],
    rem_sum: int,
    placed_mask: int,
    part_a: tuple[int, ...],
) -> SolveStep | None:
    """Evaluate a candidate-induced split ``part_a`` / ``part_b`` inside ``cage``."""
    feasible_a = _feasible_subset_masks(part_a, state.candidates)
    if not feasible_a:
        return None

    part_a_set = set(part_a)
    part_b = tuple(idx for idx in empty_cells if idx not in part_a_set)
    union_b = 0
    for cell_idx in part_b:
        union_b |= state.candidates[cell_idx]

    allowed_a = 0
    allowed_b = 0
    surviving_sums: set[int] = set()

    for mask_a in feasible_a:
        sum_a = _MASK_SUM[mask_a]
        sub_sum_b = rem_sum - sum_a
        if sub_sum_b <= 0:
            continue
        combos_b = get_cage_combination_masks(
            len(part_b), sub_sum_b, forbidden_mask=placed_mask | mask_a
        )
        valid_b_union = 0
        for mask_b in combos_b:
            if (mask_b & union_b) == mask_b and all(
                (state.candidates[cell_idx] & mask_b) != 0 for cell_idx in part_b
            ):
                valid_b_union |= mask_b
        if valid_b_union != 0:
            allowed_a |= mask_a
            allowed_b |= valid_b_union
            surviving_sums.add(sum_a)

    if allowed_a == 0 or allowed_b == 0:
        return None

    raw_elims: dict[int, int] = {}
    for cell_idx in part_a:
        raw_elims[cell_idx] = state.candidates[cell_idx] & ~allowed_a
    for cell_idx in part_b:
        raw_elims[cell_idx] = state.candidates[cell_idx] & ~allowed_b

    elims = _collect_safe_eliminations(state, raw_elims)
    if not elims:
        return None

    cage_cells_str = _format_cells(cage.cells)
    a_str = _format_cells(part_a)
    b_str = _format_cells(part_b)
    if len(surviving_sums) == 1:
        only_sum = next(iter(surviving_sums))
        sub_desc = (
            f"has forced sub-sum {only_sum}, restricting remaining cells ({b_str}) "
            f"to sum {rem_sum - only_sum}"
        )
    else:
        sums_str = ", ".join(str(total) for total in sorted(surviving_sums))
        sub_desc = (
            f"restricts sub-sums to {{{sums_str}}}, pruning incompatible candidates "
            f"across ({b_str})"
        )

    return _make_elimination_step(
        TechniqueName.CAGE_SPLITTING,
        elims,
        highlight_cells=cage.cells,
        highlight_cages=(cage.index,),
        explanation=(
            f"Cage splitting on cage ({cage_cells_str}, sum {cage.target_sum}): "
            f"subset ({a_str}) {sub_desc}."
        ),
    )


def _find_cage_splitting(state: _SolverState) -> SolveStep | None:
    """Detect Killer cage splitting via Rule-of-45 sub-cages or constrained subsets."""
    if not state.cages:
        return None

    # Pass 1: virtual-cage (Rule-of-45) exact sub-sum split inside a real cage.
    if state.virtual_cages:
        for cage in state.cages:
            empty_cells = tuple(idx for idx in cage.cells if state.grid[idx] == 0)
            if len(empty_cells) < 2:
                continue
            empty_set = frozenset(empty_cells)
            placed_digits = [state.grid[idx] for idx in cage.cells if state.grid[idx] != 0]
            rem_sum = cage.target_sum - sum(placed_digits)
            placed_mask = digits_to_mask(placed_digits)

            for vc, vc_cages in zip(
                state.virtual_cages, state.virtual_cage_real_cages, strict=True
            ):
                part_a = tuple(idx for idx in sorted(vc.cells) if state.grid[idx] == 0)
                if not (1 <= len(part_a) < len(empty_cells)):
                    continue
                if not all(idx in empty_set for idx in part_a):
                    continue
                vc_placed_sum = sum(state.grid[idx] for idx in vc.cells if state.grid[idx] != 0)
                sub_sum_a = vc.target_sum - vc_placed_sum
                sub_sum_b = rem_sum - sub_sum_a
                if sub_sum_a <= 0 or sub_sum_b <= 0:
                    continue

                part_a_set = set(part_a)
                part_b = tuple(idx for idx in empty_cells if idx not in part_a_set)

                union_a = 0
                for idx in part_a:
                    union_a |= state.candidates[idx]
                union_b = 0
                for idx in part_b:
                    union_b |= state.candidates[idx]

                combos_a = [
                    combo
                    for combo in get_cage_combination_masks(
                        len(part_a), sub_sum_a, forbidden_mask=placed_mask
                    )
                    if (combo & union_a) == combo
                    and all((state.candidates[idx] & combo) != 0 for idx in part_a)
                ]
                combos_b = [
                    combo
                    for combo in get_cage_combination_masks(
                        len(part_b), sub_sum_b, forbidden_mask=placed_mask
                    )
                    if (combo & union_b) == combo
                    and all((state.candidates[idx] & combo) != 0 for idx in part_b)
                ]
                if not combos_a or not combos_b:
                    continue

                allowed_a = 0
                allowed_b = 0
                for mask_a in combos_a:
                    for mask_b in combos_b:
                        if (mask_a & mask_b) == 0:
                            allowed_a |= mask_a
                            allowed_b |= mask_b
                if allowed_a == 0 or allowed_b == 0:
                    continue

                raw_elims: dict[int, int] = {}
                for idx in part_a:
                    raw_elims[idx] = state.candidates[idx] & ~allowed_a
                for idx in part_b:
                    raw_elims[idx] = state.candidates[idx] & ~allowed_b

                elims = _collect_safe_eliminations(state, raw_elims)
                if elims:
                    cage_cells_str = _format_cells(cage.cells)
                    a_str = _format_cells(part_a)
                    b_str = _format_cells(part_b)
                    return _make_elimination_step(
                        TechniqueName.CAGE_SPLITTING,
                        elims,
                        highlight_cells=cage.cells,
                        highlight_cages=(cage.index, *vc_cages),
                        explanation=(
                            f"Cage splitting on cage ({cage_cells_str}, sum {cage.target_sum}): "
                            f"{vc.source} fixes subset ({a_str}) to sum {sub_sum_a}, forcing "
                            f"remaining cells ({b_str}) to sum {sub_sum_b}."
                        ),
                    )

    # Pass 2: candidate-induced locked sub-sum subsets (prioritize exact k-for-k sub-sums).
    for cage in state.cages:
        empty_cells = tuple(idx for idx in cage.cells if state.grid[idx] == 0)
        if len(empty_cells) < 3:
            continue
        placed_digits = [state.grid[idx] for idx in cage.cells if state.grid[idx] != 0]
        rem_sum = cage.target_sum - sum(placed_digits)
        placed_mask = digits_to_mask(placed_digits)
        max_sub = min(_MAX_CAGE_SUBSET_SIZE, len(empty_cells) - 1)
        for subset_size in range(2, max_sub + 1):
            for part_a in itertools.combinations(empty_cells, subset_size):
                union_a = 0
                for idx in part_a:
                    union_a |= state.candidates[idx]
                if union_a.bit_count() != subset_size:
                    continue
                step = _evaluate_candidate_cage_split(
                    state, cage, empty_cells, rem_sum, placed_mask, part_a
                )
                if step is not None:
                    return step

    # Pass 3: general small-domain subset splits inside a cage.
    for cage in state.cages:
        empty_cells = tuple(idx for idx in cage.cells if state.grid[idx] == 0)
        if len(empty_cells) < 2:
            continue
        placed_digits = [state.grid[idx] for idx in cage.cells if state.grid[idx] != 0]
        rem_sum = cage.target_sum - sum(placed_digits)
        placed_mask = digits_to_mask(placed_digits)
        max_sub = min(_MAX_CAGE_SUBSET_SIZE, len(empty_cells) - 1)
        for subset_size in range(1, max_sub + 1):
            for part_a in itertools.combinations(empty_cells, subset_size):
                union_a = 0
                for idx in part_a:
                    union_a |= state.candidates[idx]
                cand_product = math.prod(state.candidates[idx].bit_count() for idx in part_a)
                if union_a.bit_count() > subset_size + 1 and cand_product > _MAX_SPLIT_CAND_PRODUCT:
                    continue
                step = _evaluate_candidate_cage_split(
                    state, cage, empty_cells, rem_sum, placed_mask, part_a
                )
                if step is not None:
                    return step

    return None


def _find_x_wing(state: _SolverState) -> SolveStep | None:
    """Detect row-based and column-based Classic X-Wing eliminations."""
    # Row-based X-Wing: 2 rows share the exact same 2 columns for a digit.
    for digit in range(1, BOARD_SIZE + 1):
        bit = 1 << (digit - 1)
        row_pairs: list[tuple[int, tuple[int, int]]] = []
        for row_idx in range(BOARD_SIZE):
            cols = [
                cell_idx % BOARD_SIZE
                for cell_idx in ROW_CELLS[row_idx]
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if len(cols) == 2:
                row_pairs.append((row_idx, (cols[0], cols[1])))

        for (r1, cols1), (r2, cols2) in itertools.combinations(row_pairs, 2):
            if cols1 != cols2:
                continue
            c1, c2 = cols1
            raw_elims: dict[int, int] = {}
            for col_idx in (c1, c2):
                for cell_idx in COL_CELLS[col_idx]:
                    row_idx = cell_idx // BOARD_SIZE
                    if (
                        row_idx not in (r1, r2)
                        and state.grid[cell_idx] == 0
                        and (state.candidates[cell_idx] & bit) != 0
                    ):
                        raw_elims[cell_idx] = bit
            elims = _collect_safe_eliminations(state, raw_elims)
            if elims:
                corners = (
                    r1 * BOARD_SIZE + c1,
                    r1 * BOARD_SIZE + c2,
                    r2 * BOARD_SIZE + c1,
                    r2 * BOARD_SIZE + c2,
                )
                return _make_elimination_step(
                    TechniqueName.X_WING,
                    elims,
                    highlight_cells=corners,
                    highlight_cages=(),
                    explanation=(
                        f"X-Wing of {digit} in rows {r1 + 1} and {r2 + 1} "
                        f"(columns {c1 + 1} and {c2 + 1}) eliminates {digit} from other cells "
                        f"in columns {c1 + 1} and {c2 + 1}."
                    ),
                )

    # Column-based X-Wing: 2 columns share the exact same 2 rows for a digit.
    for digit in range(1, BOARD_SIZE + 1):
        bit = 1 << (digit - 1)
        col_pairs: list[tuple[int, tuple[int, int]]] = []
        for col_idx in range(BOARD_SIZE):
            rows = [
                cell_idx // BOARD_SIZE
                for cell_idx in COL_CELLS[col_idx]
                if state.grid[cell_idx] == 0 and (state.candidates[cell_idx] & bit) != 0
            ]
            if len(rows) == 2:
                col_pairs.append((col_idx, (rows[0], rows[1])))

        for (c1, rows1), (c2, rows2) in itertools.combinations(col_pairs, 2):
            if rows1 != rows2:
                continue
            r1, r2 = rows1
            raw_elims = {}
            for row_idx in (r1, r2):
                for cell_idx in ROW_CELLS[row_idx]:
                    col_idx = cell_idx % BOARD_SIZE
                    if (
                        col_idx not in (c1, c2)
                        and state.grid[cell_idx] == 0
                        and (state.candidates[cell_idx] & bit) != 0
                    ):
                        raw_elims[cell_idx] = bit
            elims = _collect_safe_eliminations(state, raw_elims)
            if elims:
                corners = (
                    r1 * BOARD_SIZE + c1,
                    r1 * BOARD_SIZE + c2,
                    r2 * BOARD_SIZE + c1,
                    r2 * BOARD_SIZE + c2,
                )
                return _make_elimination_step(
                    TechniqueName.X_WING,
                    elims,
                    highlight_cells=corners,
                    highlight_cages=(),
                    explanation=(
                        f"X-Wing of {digit} in columns {c1 + 1} and {c2 + 1} "
                        f"(rows {r1 + 1} and {r2 + 1}) eliminates {digit} from other cells "
                        f"in rows {r1 + 1} and {r2 + 1}."
                    ),
                )

    return None


def _find_human_step(state: _SolverState) -> SolveStep | None:
    """Return the easiest applicable human logical deduction step, or ``None``."""
    step = _find_single_cell_cage(state)
    if step is not None:
        return step

    step = _find_naked_single(state)
    if step is not None:
        return step

    step = _find_cage_last_cell(state)
    if step is not None:
        return step

    step = _find_hidden_single(state)
    if step is not None:
        return step

    step = _find_unique_cage_combination(state)
    if step is not None:
        return step

    step = _find_rule_of_45(state)
    if step is not None:
        return step

    step = _find_cage_combination_pruning(state)
    if step is not None:
        return step

    step = _find_pointing_pair(state)
    if step is not None:
        return step

    step = _find_box_line_reduction(state)
    if step is not None:
        return step

    step = _find_naked_subset(state, 2)
    if step is not None:
        return step

    step = _find_naked_subset(state, 3)
    if step is not None:
        return step

    step = _find_hidden_subset(state, 2)
    if step is not None:
        return step

    step = _find_hidden_subset(state, 3)
    if step is not None:
        return step

    step = _find_naked_cage_subset(state)
    if step is not None:
        return step

    step = _find_cage_splitting(state)
    if step is not None:
        return step

    return _find_x_wing(state)


def _solution_matches_state(solution: Sequence[int], state: _SolverState) -> bool:
    """Return whether ``solution`` agrees with all placed cells and current candidates."""
    for idx in range(CELL_COUNT):
        digit = solution[idx]
        if state.grid[idx] != 0:
            if state.grid[idx] != digit:
                return False
        elif (state.candidates[idx] & (1 << (digit - 1))) == 0:
            return False
    return True


def _find_fallback_step(
    state: _SolverState,
    *,
    remaining_seconds: float,
    cached_solution: tuple[int, ...] | None,
) -> tuple[SolveStep | None, tuple[int, ...] | None]:
    """Use the exact solver to emit a single forced placement on the MRV empty cell.

    Args:
        state: Current stalled solver state.
        remaining_seconds: Remaining wall-clock timeout budget in seconds.
        cached_solution: Optional solution from an earlier fallback call in this run.

    Returns:
        A ``(step, solution)`` pair where ``step`` is a ``FALLBACK_SEARCH`` placement
        on the MRV cell (or ``None`` if unsolvable or out of time) and ``solution``
        is the cached exact solution for reuse within the same solve run.
    """
    if remaining_seconds <= 0.0:
        return None, cached_solution

    solution = cached_solution
    if solution is None or not _solution_matches_state(solution, state):
        current_puzzle = SudokuPuzzle(
            grid=tuple(state.grid),
            variant=state.puzzle.variant,
            cages=state.puzzle.cages,
            require_full_cage_coverage=state.puzzle.require_full_cage_coverage,
            modifiers=state.puzzle.modifiers,
        )
        exact_result = solve_puzzle(
            current_puzzle,
            max_solutions=1,
            timeout_seconds=remaining_seconds,
        )
        if exact_result.solution is None:
            return None, None
        solution = exact_result.solution
        if not _solution_matches_state(solution, state):
            return None, None

    empty_cells = [idx for idx in range(CELL_COUNT) if state.grid[idx] == 0]
    if not empty_cells:
        return None, solution

    mrv_idx = min(empty_cells, key=lambda idx: (state.candidates[idx].bit_count(), idx))
    digit = solution[mrv_idx]
    if not _is_placement_consistent(state, mrv_idx, digit):
        return None, solution

    cage_idx = state.cell_to_cage[mrv_idx]
    label = _format_cell(mrv_idx)
    cand_str = _format_digits(mask_to_digits(state.candidates[mrv_idx]))
    step = _make_placement_step(
        TechniqueName.FALLBACK_SEARCH,
        mrv_idx,
        digit,
        highlight_cells=(mrv_idx,),
        highlight_cages=(cage_idx,) if cage_idx is not None else (),
        explanation=(
            f"Exact search fallback on MRV cell {label} (candidates {{{cand_str}}}) forces {digit}."
        ),
    )
    return step, solution


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def solve_logically(
    puzzle: SudokuPuzzle,
    *,
    allow_fallback: bool = True,
    timeout_seconds: float = 5.0,
) -> LogicalSolveResult:
    """Solve a Classic or Killer puzzle using ordered human-style logical techniques.

    Applies the easiest available technique at every step and records an immutable,
    replayable ``SolveStep`` trace. When ``allow_fallback=True`` and human techniques
    stall, ``FALLBACK_SEARCH`` places one forced digit on the MRV cell via the exact
    solver and then resumes human logical deductions.

    Args:
        puzzle: Immutable ``SudokuPuzzle`` to solve.
        allow_fallback: Whether to invoke exact-search fallback when logic stalls.
        timeout_seconds: Wall-clock budget in seconds.

    Returns:
        ``LogicalSolveResult`` containing completion status, final grid, step trace,
        fallback flag, and wall-clock elapsed milliseconds.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
    """
    assert_valid_puzzle(puzzle)
    start_time = time.perf_counter()
    deadline = start_time + max(0.0, timeout_seconds)

    state = _build_state(puzzle)
    steps: list[SolveStep] = []
    used_backtracking = False
    cached_solution: tuple[int, ...] | None = None

    while any(val == 0 for val in state.grid):
        if _has_contradiction(state):
            break
        if time.perf_counter() > deadline:
            break

        step = _find_human_step(state)
        if step is None:
            if not allow_fallback:
                break
            remaining = deadline - time.perf_counter()
            step, cached_solution = _find_fallback_step(
                state,
                remaining_seconds=remaining,
                cached_solution=cached_solution,
            )
            if step is None:
                break
            used_backtracking = True

        _apply_step(state, step)
        steps.append(step)

    solved = all(val != 0 for val in state.grid)
    elapsed_ms = (time.perf_counter() - start_time) * 1000.0
    logger.debug(
        "Completed logical solve",
        extra={
            "event": "logical_solve",
            "variant": puzzle.variant.value,
            "solved": solved,
            "step_count": len(steps),
            "used_backtracking": used_backtracking,
            "elapsed_ms": round(elapsed_ms, 3),
        },
    )
    return LogicalSolveResult(
        solved=solved,
        final_grid=tuple(state.grid),
        steps=tuple(steps),
        used_backtracking=used_backtracking,
        elapsed_ms=elapsed_ms,
    )


def get_next_hint(
    puzzle: SudokuPuzzle,
    *,
    allow_fallback: bool = True,
    timeout_seconds: float = 5.0,
) -> SolveStep | None:
    """Return the single easiest applicable logical step for ``puzzle``.

    Computes only the next step without applying or revealing later deductions.
    Returns ``None`` if ``puzzle`` is already completely solved, contradicts its
    constraints, or stalls when ``allow_fallback=False``.

    Args:
        puzzle: Immutable ``SudokuPuzzle`` representing the current board state.
        allow_fallback: Whether exact-search fallback may be used if logic stalls.
        timeout_seconds: Wall-clock budget in seconds for fallback search.

    Returns:
        Next ``SolveStep`` hint, or ``None`` if no step is applicable.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
    """
    assert_valid_puzzle(puzzle)
    if all(val != 0 for val in puzzle.grid):
        return None

    state = _build_state(puzzle)
    if _has_contradiction(state):
        return None

    step = _find_human_step(state)
    if step is not None or not allow_fallback:
        return step

    fallback_step, _ = _find_fallback_step(
        state,
        remaining_seconds=max(0.0, timeout_seconds),
        cached_solution=None,
    )
    return fallback_step


def replay_steps(puzzle: SudokuPuzzle, steps: Sequence[SolveStep]) -> tuple[int, ...]:
    """Validate and replay a sequence of ``SolveStep`` records from ``puzzle``.

    Verifies that every placement is a legal candidate consistent with classic peer
    and Killer cage rules, and that every candidate elimination removes only active
    candidates without leaving any empty cell with zero candidates.

    Args:
        puzzle: Initial ``SudokuPuzzle`` state.
        steps: Ordered sequence of ``SolveStep`` deductions to replay.

    Returns:
        Final 81-element row-major grid tuple after applying all steps.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
        ValueError: If any step is empty, makes an inconsistent placement, or
            performs an invalid candidate elimination.
    """
    assert_valid_puzzle(puzzle)
    state = _build_state(puzzle)

    for step_idx, step in enumerate(steps):
        if not step.placements and not step.eliminations:
            msg = (
                f"Step {step_idx} ({step.technique.value}) contains neither placements "
                "nor eliminations."
            )
            raise ValueError(msg)

        for placement in step.placements:
            cell_idx = placement.coord.index
            digit = placement.digit
            label = placement.coord.label
            if state.grid[cell_idx] != 0:
                msg = (
                    f"Step {step_idx} ({step.technique.value}): cell {label} is already "
                    f"filled with {state.grid[cell_idx]}."
                )
                raise ValueError(msg)
            if not _is_placement_consistent(state, cell_idx, digit):
                msg = (
                    f"Step {step_idx} ({step.technique.value}): placement of {digit} at "
                    f"{label} is inconsistent with current board constraints."
                )
                raise ValueError(msg)
            _apply_placement(state, cell_idx, digit)

        for elimination in step.eliminations:
            cell_idx = elimination.coord.index
            label = elimination.coord.label
            if not elimination.digits:
                msg = (
                    f"Step {step_idx} ({step.technique.value}): elimination at {label} "
                    "specifies no digits."
                )
                raise ValueError(msg)
            if state.grid[cell_idx] != 0:
                msg = (
                    f"Step {step_idx} ({step.technique.value}): cannot eliminate candidates "
                    f"from already-filled cell {label}."
                )
                raise ValueError(msg)
            for digit in elimination.digits:
                bit = 1 << (digit - 1)
                if (state.candidates[cell_idx] & bit) == 0:
                    msg = (
                        f"Step {step_idx} ({step.technique.value}): digit {digit} is not "
                        f"a current candidate at {label}."
                    )
                    raise ValueError(msg)
                state.candidates[cell_idx] &= ~bit
            if state.candidates[cell_idx] == 0:
                msg = (
                    f"Step {step_idx} ({step.technique.value}): elimination wiped out all "
                    f"candidates at {label}."
                )
                raise ValueError(msg)

    return tuple(state.grid)
