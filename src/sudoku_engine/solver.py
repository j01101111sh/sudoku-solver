"""Exact bitmask Classic and Killer Sudoku solver with Rule-of-45 pruning.

This module provides precomputed 9x9 board geometry tables, mathematically
sound Rule-of-45 virtual cage derivation (innies and outies across rows,
columns, boxes, and contiguous bands/chutes), and a high-performance exact
constraint-propagation and MRV backtracking solver supporting both Classic
and Killer Sudoku variants.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sudoku_engine.combinations import get_cage_combination_masks
from sudoku_engine.constraints import (
    ALL_HOUSES,
    BOX_CELLS,
    CELL_PEER_SETS,
    CELL_PEERS,
    COL_CELLS,
    ROW_CELLS,
    build_houses,
    build_peer_table,
)
from sudoku_engine.models import (
    ALL_DIGITS_MASK,
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    KillerCage,
    PuzzleVariant,
    SolveResult,
    SolverTelemetry,
    SolveStatus,
    SudokuPuzzle,
)
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "ALL_HOUSES",
    "BOX_CELLS",
    "CELL_PEERS",
    "CELL_PEER_SETS",
    "COL_CELLS",
    "ROW_CELLS",
    "VirtualCage",
    "count_solutions",
    "derive_rule_of_45_cages",
    "is_valid_solution",
    "solve_puzzle",
]

logger = logging.getLogger(__name__)

_HOUSE_SUM: Final[int] = 45
_MAX_VIRTUAL_CAGE_SIZE: Final[int] = 4
_TIMEOUT_CHECK_INTERVAL_MASK: Final[int] = 15

# ---------------------------------------------------------------------------
# Precomputed 9x9 board geometry lookups
# ---------------------------------------------------------------------------

_CELL_ROW: Final[tuple[int, ...]] = tuple(index // BOARD_SIZE for index in range(CELL_COUNT))
_CELL_COL: Final[tuple[int, ...]] = tuple(index % BOARD_SIZE for index in range(CELL_COUNT))
_CELL_BOX: Final[tuple[int, ...]] = tuple(
    ((index // BOARD_SIZE) // BOX_SIZE) * BOX_SIZE + ((index % BOARD_SIZE) // BOX_SIZE)
    for index in range(CELL_COUNT)
)

_CELL_HOUSE_MASK: Final[tuple[int, ...]] = tuple(
    (1 << _CELL_ROW[index])
    | (1 << (BOARD_SIZE + _CELL_COL[index]))
    | (1 << (2 * BOARD_SIZE + _CELL_BOX[index]))
    for index in range(CELL_COUNT)
)

_ALL_HOUSES_DIRTY_MASK: Final[int] = (1 << len(ALL_HOUSES)) - 1

# ---------------------------------------------------------------------------
# Precomputed 9-bit candidate mask lookup tables
# ---------------------------------------------------------------------------

_DIGIT_BIT: Final[tuple[int, ...]] = (0,) + tuple(1 << (d - 1) for d in range(1, BOARD_SIZE + 1))

_POPCOUNT: Final[tuple[int, ...]] = tuple(mask.bit_count() for mask in range(ALL_DIGITS_MASK + 1))

_SINGLE_BIT_DIGIT: Final[tuple[int, ...]] = tuple(
    mask.bit_length() if mask.bit_count() == 1 else 0 for mask in range(ALL_DIGITS_MASK + 1)
)

_MASK_DIGITS: Final[tuple[tuple[int, ...], ...]] = tuple(
    tuple(d for d in range(1, BOARD_SIZE + 1) if mask & (1 << (d - 1)))
    for mask in range(ALL_DIGITS_MASK + 1)
)

_MASK_BITS: Final[tuple[tuple[int, ...], ...]] = tuple(
    tuple(1 << (d - 1) for d in range(1, BOARD_SIZE + 1) if mask & (1 << (d - 1)))
    for mask in range(ALL_DIGITS_MASK + 1)
)

# ---------------------------------------------------------------------------
# Precomputed Rule-of-45 regions (81-bit cell masks, house count, label)
# ---------------------------------------------------------------------------


def _cells_to_board_mask(cells: Sequence[int]) -> int:
    """Encode board cell indices ``0..80`` into an 81-bit integer mask."""
    board_mask = 0
    for index in cells:
        board_mask |= 1 << index
    return board_mask


def _board_mask_to_cells(board_mask: int) -> tuple[int, ...]:
    """Decode an 81-bit board mask into an ascending tuple of cell indices."""
    cells: list[int] = []
    remaining = board_mask
    while remaining:
        lsb = remaining & -remaining
        cells.append(lsb.bit_length() - 1)
        remaining ^= lsb
    return tuple(cells)


def _build_rule_of_45_regions() -> tuple[tuple[int, int, str], ...]:
    """Build all Rule-of-45 candidate regions as ``(board_mask, num_houses, label)``.

    Includes every single row, single column, single 3x3 box, contiguous
    2-house, 3-house, and 4-house row bands and column chutes, plus orthogonally
    adjacent 2-box pairs.
    """
    regions: list[tuple[int, int, str]] = []
    seen_masks: set[int] = set()

    def _add_region(cells: Sequence[int], num_houses: int, label: str) -> None:
        mask = _cells_to_board_mask(cells)
        if mask not in seen_masks:
            seen_masks.add(mask)
            regions.append((mask, num_houses, label))

    for row in range(BOARD_SIZE):
        _add_region(ROW_CELLS[row], 1, f"row {row + 1}")
    for col in range(BOARD_SIZE):
        _add_region(COL_CELLS[col], 1, f"col {col + 1}")
    for box in range(BOARD_SIZE):
        _add_region(BOX_CELLS[box], 1, f"box {box + 1}")

    for span in (2, 3, 4):
        for start_row in range(BOARD_SIZE - span + 1):
            band_cells = [
                cell for row in range(start_row, start_row + span) for cell in ROW_CELLS[row]
            ]
            _add_region(band_cells, span, f"rows {start_row + 1}-{start_row + span}")

    for span in (2, 3, 4):
        for start_col in range(BOARD_SIZE - span + 1):
            chute_cells = [
                cell for col in range(start_col, start_col + span) for cell in COL_CELLS[col]
            ]
            _add_region(chute_cells, span, f"cols {start_col + 1}-{start_col + span}")

    for box_row in range(BOX_SIZE):
        for box_col in range(BOX_SIZE):
            box_idx = box_row * BOX_SIZE + box_col
            if box_col + 1 < BOX_SIZE:
                right_idx = box_idx + 1
                _add_region(
                    BOX_CELLS[box_idx] + BOX_CELLS[right_idx],
                    2,
                    f"boxes {box_idx + 1}+{right_idx + 1}",
                )
            if box_row + 1 < BOX_SIZE:
                down_idx = box_idx + BOX_SIZE
                _add_region(
                    BOX_CELLS[box_idx] + BOX_CELLS[down_idx],
                    2,
                    f"boxes {box_idx + 1}+{down_idx + 1}",
                )

    return tuple(regions)


_RULE_OF_45_REGIONS: Final[tuple[tuple[int, int, str], ...]] = _build_rule_of_45_regions()


@dataclass(frozen=True, slots=True)
class VirtualCage:
    """A derived arithmetic sum constraint inferred via the Rule of 45.

    Attributes:
        cells: Ascending tuple of flat board indices (``0..80``) covered by this
            virtual cage.
        target_sum: Derived exact sum of the digits in ``cells``.
        is_distinct: ``True`` if and only if all cells in ``cells`` are guaranteed
            to hold pairwise distinct digits (all belong to a single row, column,
            3x3 box, or single original Killer cage). When ``False``, repeated
            digits across cells are permitted.
        source: Human-readable label identifying the Rule-of-45 region and
            innie/outie derivation (for example ``"box 1 innies"``).
    """

    cells: tuple[int, ...]
    target_sum: int
    is_distinct: bool
    source: str


def _cells_are_distinct(cells: tuple[int, ...], cell_to_cage: tuple[int, ...]) -> bool:
    """Return ``True`` iff all ``cells`` share a single house or original cage.

    Args:
        cells: Non-empty tuple of flat board indices in ``0..80``.
        cell_to_cage: 81-element lookup mapping each cell index to its original
            cage index, or ``-1`` if uncovered.

    Returns:
        ``True`` when every pair of cells in ``cells`` is guaranteed to hold
        distinct digits in any valid solution; ``False`` otherwise.
    """
    if len(cells) <= 1:
        return True
    first = cells[0]
    row0 = _CELL_ROW[first]
    if all(_CELL_ROW[cell] == row0 for cell in cells):
        return True
    col0 = _CELL_COL[first]
    if all(_CELL_COL[cell] == col0 for cell in cells):
        return True
    box0 = _CELL_BOX[first]
    if all(_CELL_BOX[cell] == box0 for cell in cells):
        return True
    cage0 = cell_to_cage[first]
    return cage0 != -1 and all(cell_to_cage[cell] == cage0 for cell in cells)


def derive_rule_of_45_cages(cages: Sequence[KillerCage]) -> tuple[VirtualCage, ...]:
    """Derive mathematically sound Rule-of-45 virtual cages (innies and outies).

    Inspects every single row, column, 3x3 box, contiguous 2/3/4-house row band
    and column chute, and adjacent 2-box pair. For each region ``R`` spanning
    ``k`` disjoint houses (exact sum ``45 * k``):

    - **Innies**: Let ``U`` be the cells of ``R`` not covered by cages fully
      contained in ``R``. When ``1 <= len(U) <= 4`` and ``U`` does not match an
      existing cage, ``sum(U) = 45 * k - sum(contained cages)``.
    - **Outies**: When intersecting cages cover all of ``R``, let ``O`` be the
      cells of those cages lying outside ``R``. When ``1 <= len(O) <= 4`` and
      ``O`` does not match an existing cage,
      ``sum(O) = sum(intersecting cages) - 45 * k``.

    ``is_distinct`` is set to ``True`` if and only if all cells of the virtual
    cage lie in a single row, single column, single 3x3 box, or single original
    Killer cage. Virtual cages are deduplicated by ``(cells, target_sum,
    is_distinct)`` and ordered smallest/tightest first.

    Args:
        cages: Sequence of Killer Sudoku cages.

    Returns:
        Deduplicated tuple of derived :class:`VirtualCage` constraints.
    """
    if not cages:
        return ()

    cell_to_cage_list = [-1] * CELL_COUNT
    cage_entries: list[tuple[int, int]] = []
    existing_cage_masks: set[int] = set()

    for cage_idx, cage in enumerate(cages):
        cage_mask = 0
        for coord in cage.cells:
            cell_idx = coord.index
            cage_mask |= 1 << cell_idx
            if cell_to_cage_list[cell_idx] == -1:
                cell_to_cage_list[cell_idx] = cage_idx
        cage_entries.append((cage_mask, cage.target_sum))
        existing_cage_masks.add(cage_mask)

    cell_to_cage = tuple(cell_to_cage_list)
    derived: list[VirtualCage] = []
    seen_keys: set[tuple[tuple[int, ...], int, bool]] = set()

    for region_mask, num_houses, label in _RULE_OF_45_REGIONS:
        region_sum = _HOUSE_SUM * num_houses

        contained_union = 0
        contained_sum = 0
        contained_disjoint = True

        intersecting_union = 0
        intersecting_sum = 0
        intersecting_disjoint = True

        for cage_mask, target_sum in cage_entries:
            if (cage_mask & region_mask) == cage_mask:
                if contained_union & cage_mask:
                    contained_disjoint = False
                contained_union |= cage_mask
                contained_sum += target_sum

            if cage_mask & region_mask:
                if intersecting_union & cage_mask:
                    intersecting_disjoint = False
                intersecting_union |= cage_mask
                intersecting_sum += target_sum

        if contained_disjoint:
            innie_mask = region_mask & ~contained_union
            innie_count = innie_mask.bit_count()
            if 1 <= innie_count <= _MAX_VIRTUAL_CAGE_SIZE and innie_mask not in existing_cage_masks:
                innie_cells = _board_mask_to_cells(innie_mask)
                innie_sum = region_sum - contained_sum
                is_distinct = _cells_are_distinct(innie_cells, cell_to_cage)
                key = (innie_cells, innie_sum, is_distinct)
                if key not in seen_keys:
                    seen_keys.add(key)
                    derived.append(
                        VirtualCage(
                            cells=innie_cells,
                            target_sum=innie_sum,
                            is_distinct=is_distinct,
                            source=f"{label} innies",
                        )
                    )

        if intersecting_disjoint and (intersecting_union & region_mask) == region_mask:
            outie_mask = intersecting_union & ~region_mask
            outie_count = outie_mask.bit_count()
            if 1 <= outie_count <= _MAX_VIRTUAL_CAGE_SIZE and outie_mask not in existing_cage_masks:
                outie_cells = _board_mask_to_cells(outie_mask)
                outie_sum = intersecting_sum - region_sum
                is_distinct = _cells_are_distinct(outie_cells, cell_to_cage)
                key = (outie_cells, outie_sum, is_distinct)
                if key not in seen_keys:
                    seen_keys.add(key)
                    derived.append(
                        VirtualCage(
                            cells=outie_cells,
                            target_sum=outie_sum,
                            is_distinct=is_distinct,
                            source=f"{label} outies",
                        )
                    )

    derived.sort(key=lambda vc: (len(vc.cells), not vc.is_distinct, vc.cells, vc.target_sum))
    return tuple(derived)


# ---------------------------------------------------------------------------
# Internal exact solver structures and constraint propagation helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _CageConstraint:
    """Internal representation of an original Killer cage or virtual cage."""

    cells: tuple[int, ...]
    target_sum: int
    is_distinct: bool


class _SearchState:
    """Mutable search telemetry, limits, and collected solution accumulator."""

    __slots__ = (
        "backtracks",
        "deadline",
        "max_nodes",
        "max_solutions",
        "nodes_explored",
        "propagation_steps",
        "solutions",
        "timed_out",
    )

    def __init__(
        self,
        *,
        max_solutions: int,
        max_nodes: int,
        deadline: float,
    ) -> None:
        """Initialize search limits and zeroed counters."""
        self.max_solutions = max_solutions
        self.max_nodes = max_nodes
        self.deadline = deadline
        self.nodes_explored = 0
        self.backtracks = 0
        self.propagation_steps = 0
        self.timed_out = False
        self.solutions: list[tuple[int, ...]] = []


def _bipartite_combo_reachability(
    cell_masks: list[int],
    combo: int,
    m: int,
) -> list[int] | None:
    """Compute exact per-cell reachable digit masks for a distinct ``combo``.

    Uses Kuhn's augmenting-path bipartite matching followed by Warshall
    transitive closure on the residual cell graph (Régin's AllDifferent GAC)
    in ``O(m^2)`` time for ``m <= 9``, avoiding exponential permutation search.

    Args:
        cell_masks: Candidate bitmasks for the ``m`` empty cage cells.
        combo: 9-bit mask of ``m`` distinct digits to assign bijectively.
        m: Number of empty cells (equal to ``combo.bit_count()``).

    Returns:
        A list of length ``m`` giving the exact bitmask of digits from ``combo``
        each cell can take in at least one valid bijection, or ``None`` if no
        valid assignment of ``combo`` exists.
    """
    cm = [mask & combo for mask in cell_masks]
    union_cm = 0
    all_full = True
    for restricted in cm:
        if restricted == 0:
            return None
        union_cm |= restricted
        if restricted != combo:
            all_full = False
    if union_cm != combo:
        return None
    if all_full:
        return [combo] * m

    combo_bits = _MASK_BITS[combo]
    local_adj = [0] * m
    for u in range(m):
        restricted = cm[u]
        adj_mask = 0
        for j in range(m):
            if restricted & combo_bits[j]:
                adj_mask |= 1 << j
        local_adj[u] = adj_mask

    match_digit = [-1] * m
    match_cell = [-1] * m

    # Fast greedy seed matching before augmenting paths.
    for u in range(m):
        avail = local_adj[u]
        while avail:
            lsb = avail & -avail
            j = lsb.bit_length() - 1
            avail ^= lsb
            if match_digit[j] == -1:
                match_digit[j] = u
                match_cell[u] = j
                break

    def _augment(u: int, visited: int) -> tuple[bool, int]:
        avail = local_adj[u] & ~visited
        while avail:
            lsb = avail & -avail
            j = lsb.bit_length() - 1
            avail ^= lsb
            visited |= lsb
            prev_u = match_digit[j]
            if prev_u == -1:
                match_digit[j] = u
                match_cell[u] = j
                return True, visited
            found, visited = _augment(prev_u, visited)
            if found:
                match_digit[j] = u
                match_cell[u] = j
                return True, visited
        return False, visited

    for u in range(m):
        if match_cell[u] == -1:
            found, _ = _augment(u, 0)
            if not found:
                return None

    # Build directed graph over cells: edge u -> v iff cell u can take match_cell[v].
    adj = [0] * m
    for u in range(m):
        edge_mask = 0
        avail = local_adj[u]
        while avail:
            lsb = avail & -avail
            j = lsb.bit_length() - 1
            avail ^= lsb
            edge_mask |= 1 << match_digit[j]
        adj[u] = edge_mask

    tc = adj[:]
    for k in range(m):
        bit_k = 1 << k
        rk = tc[k]
        for i in range(m):
            if tc[i] & bit_k:
                tc[i] |= rk

    combo_reach = [0] * m
    for u in range(m):
        bit_u = 1 << u
        edges = adj[u]
        r_mask = 0
        while edges:
            lsb = edges & -edges
            v = lsb.bit_length() - 1
            edges ^= lsb
            if tc[v] & bit_u:
                r_mask |= combo_bits[match_cell[v]]
        combo_reach[u] = r_mask

    return combo_reach


def _prune_non_distinct_cage(
    cell_masks: list[int],
    rem_sum: int,
) -> list[int] | None:
    """Compute exact per-cell reachable masks for a non-distinct virtual cage.

    Digits are permitted to repeat across cells (sound for multi-house virtual
    cages whose cells do not all share a house or original cage).

    Args:
        cell_masks: Candidate bitmasks for the ``m`` empty cells (``2 <= m <= 4``).
        rem_sum: Remaining sum required across the empty cells.

    Returns:
        List of reachable candidate masks per empty cell, or ``None`` if no
        combination of digits from ``cell_masks`` sums to ``rem_sum``.
    """
    m = len(cell_masks)
    if rem_sum < m or rem_sum > BOARD_SIZE * m:
        return None

    if m == 2:
        m0, m1 = cell_masks[0], cell_masks[1]
        r0 = 0
        r1 = 0
        for d0 in _MASK_DIGITS[m0]:
            d1 = rem_sum - d0
            if 1 <= d1 <= BOARD_SIZE:
                b1 = _DIGIT_BIT[d1]
                if m1 & b1:
                    r0 |= _DIGIT_BIT[d0]
                    r1 |= b1
        if r0 == 0:
            return None
        return [r0, r1]

    # Exact subset-sum reachability DP via integer shift bitmasks (sums <= 36).
    prefix = [1] * (m + 1)
    for i in range(m):
        prev = prefix[i]
        nxt = 0
        for d in _MASK_DIGITS[cell_masks[i]]:
            nxt |= prev << d
        prefix[i + 1] = nxt

    if ((prefix[m] >> rem_sum) & 1) == 0:
        return None

    suffix = [1] * (m + 1)
    for i in range(m - 1, -1, -1):
        nxt_s = suffix[i + 1]
        cur = 0
        for d in _MASK_DIGITS[cell_masks[i]]:
            cur |= nxt_s << d
        suffix[i] = cur

    reach = [0] * m
    for i in range(m):
        pref_mask = prefix[i]
        suff_mask = suffix[i + 1]
        # Convolve pref_mask and suff_mask to find all sums achievable by cells != i.
        others = 0
        rem_pref = pref_mask
        while rem_pref:
            lsb = rem_pref & -rem_pref
            others |= suff_mask << (lsb.bit_length() - 1)
            rem_pref ^= lsb

        r_mask = 0
        for d in _MASK_DIGITS[cell_masks[i]]:
            needed = rem_sum - d
            if needed >= 0 and ((others >> needed) & 1):
                r_mask |= _DIGIT_BIT[d]
        if r_mask == 0:
            return None
        reach[i] = r_mask

    return reach


def _prune_distinct_cage(
    cell_masks: list[int],
    rem_sum: int,
    placed_mask: int,
) -> tuple[list[int], int] | None:
    """Compute exact per-cell reachable masks and mandatory digits for a distinct cage.

    Args:
        cell_masks: Candidate bitmasks for the ``m`` empty cells (``m >= 2``).
        rem_sum: Remaining sum required across the empty cells.
        placed_mask: 9-bit mask of digits already placed in this cage.

    Returns:
        A ``(reach_masks, mandatory_mask)`` tuple where ``reach_masks[i]`` holds
        all digits that cell ``i`` can take in at least one valid cage assignment
        and ``mandatory_mask`` holds digits present in every feasible combination,
        or ``None`` if no feasible combination exists.
    """
    m = len(cell_masks)
    union_mask = 0
    for mask in cell_masks:
        union_mask |= mask

    forbidden_mask = (ALL_DIGITS_MASK ^ union_mask) | placed_mask
    combo_masks = get_cage_combination_masks(m, rem_sum, forbidden_mask=forbidden_mask)
    if not combo_masks:
        return None

    if m == 2:
        m0, m1 = cell_masks[0], cell_masks[1]
        r0 = 0
        r1 = 0
        mandatory = ALL_DIGITS_MASK
        found_any = False
        for combo in combo_masks:
            b0 = combo & -combo
            b1 = combo ^ b0
            matched = False
            if (m0 & b0) and (m1 & b1):
                r0 |= b0
                r1 |= b1
                matched = True
            if (m0 & b1) and (m1 & b0):
                r0 |= b1
                r1 |= b0
                matched = True
            if matched:
                found_any = True
                mandatory &= combo
        if not found_any:
            return None
        return [r0, r1], mandatory

    if m == 3:
        m0, m1, m2 = cell_masks[0], cell_masks[1], cell_masks[2]
        r0 = 0
        r1 = 0
        r2 = 0
        mandatory = ALL_DIGITS_MASK
        found_any = False
        for combo in combo_masks:
            c0 = m0 & combo
            c1 = m1 & combo
            c2 = m2 & combo
            if not c0 or not c1 or not c2 or (c0 | c1 | c2) != combo:
                continue
            b0 = combo & -combo
            rem = combo ^ b0
            b1 = rem & -rem
            b2 = rem ^ b1
            matched = False
            if (c0 & b0) and (c1 & b1) and (c2 & b2):
                r0 |= b0
                r1 |= b1
                r2 |= b2
                matched = True
            if (c0 & b0) and (c1 & b2) and (c2 & b1):
                r0 |= b0
                r1 |= b2
                r2 |= b1
                matched = True
            if (c0 & b1) and (c1 & b0) and (c2 & b2):
                r0 |= b1
                r1 |= b0
                r2 |= b2
                matched = True
            if (c0 & b1) and (c1 & b2) and (c2 & b0):
                r0 |= b1
                r1 |= b2
                r2 |= b0
                matched = True
            if (c0 & b2) and (c1 & b0) and (c2 & b1):
                r0 |= b2
                r1 |= b0
                r2 |= b1
                matched = True
            if (c0 & b2) and (c1 & b1) and (c2 & b0):
                r0 |= b2
                r1 |= b1
                r2 |= b0
                matched = True
            if matched:
                found_any = True
                mandatory &= combo
        if not found_any:
            return None
        return [r0, r1, r2], mandatory

    reach = [0] * m
    mandatory = ALL_DIGITS_MASK
    found_any = False
    for combo in combo_masks:
        combo_reach = _bipartite_combo_reachability(cell_masks, combo, m)
        if combo_reach is not None:
            found_any = True
            mandatory &= combo
            for i in range(m):
                reach[i] |= combo_reach[i]

    if not found_any:
        return None
    return reach, mandatory


class _ExactSolver:
    """Compiled exact solver instance for a single validated Classic or Killer puzzle."""

    __slots__ = (
        "_all_houses_dirty_mask",
        "_cell_constraint_mask",
        "_cell_house_mask",
        "_cell_min_cage_size",
        "_constraints",
        "_extended_peers",
        "_houses",
        "_is_killer",
    )

    def __init__(
        self,
        puzzle: SudokuPuzzle,
        virtual_cages: tuple[VirtualCage, ...],
    ) -> None:
        """Compile peer lists, houses, and cage constraint indices for ``puzzle``."""
        self._is_killer = puzzle.variant is PuzzleVariant.KILLER and bool(puzzle.cages)

        base_peers = build_peer_table(puzzle.modifiers)
        houses = build_houses(puzzle.modifiers)
        self._houses = houses
        if houses is ALL_HOUSES:
            self._cell_house_mask = _CELL_HOUSE_MASK
            self._all_houses_dirty_mask = _ALL_HOUSES_DIRTY_MASK
        else:
            cell_h_masks = [0] * CELL_COUNT
            for h_idx, house in enumerate(houses):
                bit = 1 << h_idx
                for cell in house:
                    cell_h_masks[cell] |= bit
            self._cell_house_mask = tuple(cell_h_masks)
            self._all_houses_dirty_mask = (1 << len(houses)) - 1

        constraints: list[_CageConstraint] = []
        cell_min_cage_size = [BOARD_SIZE + 1] * CELL_COUNT

        if self._is_killer:
            peer_sets = [set(peers) for peers in base_peers]
            for cage in puzzle.cages:
                indices = tuple(sorted(coord.index for coord in cage.cells))
                constraints.append(
                    _CageConstraint(
                        cells=indices,
                        target_sum=cage.target_sum,
                        is_distinct=True,
                    )
                )
                cage_size = len(indices)
                for idx in indices:
                    if cage_size < cell_min_cage_size[idx]:
                        cell_min_cage_size[idx] = cage_size
                    for other in indices:
                        if other != idx:
                            peer_sets[idx].add(other)

            for vc in virtual_cages:
                constraints.append(
                    _CageConstraint(
                        cells=vc.cells,
                        target_sum=vc.target_sum,
                        is_distinct=vc.is_distinct,
                    )
                )
                vc_size = len(vc.cells)
                for idx in vc.cells:
                    if vc_size < cell_min_cage_size[idx]:
                        cell_min_cage_size[idx] = vc_size

            self._extended_peers = tuple(tuple(sorted(peers)) for peers in peer_sets)
        else:
            self._extended_peers = base_peers

        self._constraints = tuple(constraints)
        self._cell_min_cage_size = tuple(cell_min_cage_size)

        cell_c_masks = [0] * CELL_COUNT
        for c_idx, constraint in enumerate(self._constraints):
            bit = 1 << c_idx
            for cell in constraint.cells:
                cell_c_masks[cell] |= bit
        self._cell_constraint_mask = tuple(cell_c_masks)

    def _propagate(
        self,
        cands: list[int],
        grid: list[int],
        unsolved: int,
        pending_assign: list[int],
        dirty_houses: int,
        dirty_constraints: int,
        state: _SearchState,
    ) -> int:
        """Propagate singles, hidden singles, and Killer/Rule-of-45 constraints.

        Returns:
            Remaining ``unsolved`` cell count on consistency, or ``-1`` if a
            contradiction is detected.
        """
        extended_peers = self._extended_peers
        houses = self._houses
        cell_house_mask = self._cell_house_mask
        cell_constraint_mask = self._cell_constraint_mask
        constraints = self._constraints
        is_killer = self._is_killer

        def _eliminate(cell: int, remove_bits: int) -> bool:
            nonlocal dirty_houses, dirty_constraints
            current = cands[cell]
            removed = current & remove_bits
            if not removed:
                return True
            updated = current ^ removed
            if updated == 0:
                return False
            cands[cell] = updated
            state.propagation_steps += 1
            dirty_houses |= cell_house_mask[cell]
            if is_killer:
                dirty_constraints |= cell_constraint_mask[cell]
            if _POPCOUNT[updated] == 1 and grid[cell] == 0:
                pending_assign.append(cell)
            return True

        def _assign(cell: int, digit_bit: int) -> bool:
            nonlocal unsolved, dirty_houses, dirty_constraints
            existing = grid[cell]
            if existing != 0:
                return _DIGIT_BIT[existing] == digit_bit
            current = cands[cell]
            if (current & digit_bit) == 0:
                return False
            grid[cell] = _SINGLE_BIT_DIGIT[digit_bit]
            unsolved -= 1
            if current != digit_bit:
                cands[cell] = digit_bit
                state.propagation_steps += 1
                dirty_houses |= cell_house_mask[cell]
            if is_killer:
                dirty_constraints |= cell_constraint_mask[cell]
            for peer in extended_peers[cell]:
                peer_mask = cands[peer]
                if peer_mask & digit_bit:
                    new_mask = peer_mask ^ digit_bit
                    if new_mask == 0:
                        return False
                    cands[peer] = new_mask
                    state.propagation_steps += 1
                    dirty_houses |= cell_house_mask[peer]
                    if is_killer:
                        dirty_constraints |= cell_constraint_mask[peer]
                    if _POPCOUNT[new_mask] == 1 and grid[peer] == 0:
                        pending_assign.append(peer)
            return True

        while True:
            # 1. Drain Naked Singles queue.
            while pending_assign:
                cell = pending_assign.pop()
                if grid[cell] == 0 and not _assign(cell, cands[cell]):
                    return -1

            if unsolved == 0 and not is_killer:
                return 0

            # 2. Hidden Singles across dirty houses.
            if dirty_houses:
                houses_to_check = dirty_houses
                dirty_houses = 0
                made_progress = False
                while houses_to_check:
                    lsb = houses_to_check & -houses_to_check
                    house_idx = lsb.bit_length() - 1
                    houses_to_check ^= lsb
                    house = houses[house_idx]

                    seen_once = 0
                    seen_twice = 0
                    placed_mask = 0
                    for cell in house:
                        mask = cands[cell]
                        seen_twice |= seen_once & mask
                        seen_once |= mask
                        if grid[cell] != 0:
                            placed_mask |= mask

                    if seen_once != ALL_DIGITS_MASK:
                        return -1

                    hidden_bits = (seen_once & ~seen_twice) & ~placed_mask
                    if hidden_bits:
                        for cell in house:
                            if grid[cell] == 0:
                                forced = cands[cell] & hidden_bits
                                if forced:
                                    if _POPCOUNT[forced] != 1:
                                        return -1
                                    if not _assign(cell, forced):
                                        return -1
                                    made_progress = True
                if made_progress or pending_assign:
                    continue

            # 3. Killer & Rule-of-45 cage propagation across dirty constraints.
            if is_killer and dirty_constraints:
                constraints_to_check = dirty_constraints
                dirty_constraints = 0
                made_progress = False
                while constraints_to_check:
                    lsb = constraints_to_check & -constraints_to_check
                    c_idx = lsb.bit_length() - 1
                    constraints_to_check ^= lsb
                    constraint = constraints[c_idx]

                    placed_sum = 0
                    placed_mask = 0
                    empty_cells: list[int] = []
                    for cell in constraint.cells:
                        val = grid[cell]
                        if val != 0:
                            bit = _DIGIT_BIT[val]
                            if constraint.is_distinct and (placed_mask & bit):
                                return -1
                            placed_mask |= bit
                            placed_sum += val
                        else:
                            empty_cells.append(cell)

                    rem_sum = constraint.target_sum - placed_sum
                    rem_count = len(empty_cells)

                    if rem_count == 0:
                        if rem_sum != 0:
                            return -1
                        continue

                    if rem_count == 1:
                        if not (1 <= rem_sum <= BOARD_SIZE):
                            return -1
                        digit_bit = _DIGIT_BIT[rem_sum]
                        if constraint.is_distinct and (placed_mask & digit_bit):
                            return -1
                        if not _assign(empty_cells[0], digit_bit):
                            return -1
                        made_progress = True
                        continue

                    cell_masks = [cands[cell] for cell in empty_cells]
                    if constraint.is_distinct:
                        pruned = _prune_distinct_cage(cell_masks, rem_sum, placed_mask)
                        if pruned is None:
                            return -1
                        reach_masks, mandatory_mask = pruned
                    else:
                        reach_only = _prune_non_distinct_cage(cell_masks, rem_sum)
                        if reach_only is None:
                            return -1
                        reach_masks = reach_only
                        mandatory_mask = 0

                    for cell, allowed in zip(empty_cells, reach_masks, strict=True):
                        remove = cands[cell] & ~allowed
                        if remove:
                            if not _eliminate(cell, remove):
                                return -1
                            made_progress = True

                    # Locked mandatory cage digits aligned on a single house.
                    if mandatory_mask:
                        rem_mand = mandatory_mask
                        while rem_mand:
                            digit_bit = rem_mand & -rem_mand
                            rem_mand ^= digit_bit
                            holders = [cell for cell in empty_cells if cands[cell] & digit_bit]
                            if not holders:
                                return -1
                            first_holder = holders[0]
                            holder_set = set(holders)

                            row0 = _CELL_ROW[first_holder]
                            if all(_CELL_ROW[h] == row0 for h in holders):
                                for cell in ROW_CELLS[row0]:
                                    if cell not in holder_set and (cands[cell] & digit_bit):
                                        if not _eliminate(cell, digit_bit):
                                            return -1
                                        made_progress = True

                            col0 = _CELL_COL[first_holder]
                            if all(_CELL_COL[h] == col0 for h in holders):
                                for cell in COL_CELLS[col0]:
                                    if cell not in holder_set and (cands[cell] & digit_bit):
                                        if not _eliminate(cell, digit_bit):
                                            return -1
                                        made_progress = True

                            box0 = _CELL_BOX[first_holder]
                            if all(_CELL_BOX[h] == box0 for h in holders):
                                for cell in BOX_CELLS[box0]:
                                    if cell not in holder_set and (cands[cell] & digit_bit):
                                        if not _eliminate(cell, digit_bit):
                                            return -1
                                        made_progress = True

                if made_progress or pending_assign or dirty_houses or dirty_constraints:
                    continue

            return unsolved

    def _select_branch_cell(self, cands: list[int], grid: list[int]) -> int:
        """Select the next unsolved cell using MRV with Killer cage tie-breaking."""
        best_cell = -1
        best_count = BOARD_SIZE + 1
        best_cage_size = BOARD_SIZE + 2
        is_killer = self._is_killer
        min_cage_sizes = self._cell_min_cage_size

        for cell in range(CELL_COUNT):
            if grid[cell] != 0:
                continue
            count = _POPCOUNT[cands[cell]]
            if not is_killer:
                if count < best_count:
                    best_count = count
                    best_cell = cell
                    if count == 2:
                        return cell
            else:
                cage_size = min_cage_sizes[cell]
                if count < best_count or (count == best_count and cage_size < best_cage_size):
                    best_count = count
                    best_cage_size = cage_size
                    best_cell = cell
                    if count == 2 and cage_size <= 2:
                        return cell

        return best_cell

    def _search(
        self,
        cands: list[int],
        grid: list[int],
        unsolved: int,
        state: _SearchState,
    ) -> None:
        """Depth-first MRV backtracking search with full propagation at each node."""
        if len(state.solutions) >= state.max_solutions or state.timed_out:
            return

        branch_cell = self._select_branch_cell(cands, grid)
        branch_bits = _MASK_BITS[cands[branch_cell]]

        for digit_bit in branch_bits:
            if len(state.solutions) >= state.max_solutions or state.timed_out:
                return

            if state.nodes_explored >= state.max_nodes:
                state.timed_out = True
                return

            if (state.nodes_explored & _TIMEOUT_CHECK_INTERVAL_MASK) == 0 and (
                time.perf_counter() >= state.deadline
            ):
                state.timed_out = True
                return

            state.nodes_explored += 1

            next_cands = cands[:]
            next_grid = grid[:]
            next_cands[branch_cell] = digit_bit

            next_unsolved = self._propagate(
                next_cands,
                next_grid,
                unsolved,
                [branch_cell],
                self._cell_house_mask[branch_cell],
                self._cell_constraint_mask[branch_cell] if self._is_killer else 0,
                state,
            )
            if next_unsolved == -1:
                state.backtracks += 1
                continue

            if next_unsolved == 0:
                state.solutions.append(tuple(next_grid))
                continue

            self._search(next_cands, next_grid, next_unsolved, state)

    def solve(
        self,
        puzzle: SudokuPuzzle,
        *,
        max_solutions: int,
        timeout_seconds: float,
        max_nodes: int,
        start_time: float,
    ) -> tuple[SolveStatus, tuple[tuple[int, ...], ...], _SearchState]:
        """Run initial constraint propagation followed by exact backtracking search."""
        deadline = start_time + timeout_seconds
        state = _SearchState(
            max_solutions=max_solutions,
            max_nodes=max_nodes,
            deadline=deadline,
        )

        if timeout_seconds == 0.0 or time.perf_counter() >= deadline:
            state.timed_out = True
            return SolveStatus.TIMEOUT, (), state

        state.nodes_explored = 1
        cands = [ALL_DIGITS_MASK] * CELL_COUNT
        grid = [0] * CELL_COUNT
        pending_assign: list[int] = []

        for idx, value in enumerate(puzzle.grid):
            if value != 0:
                cands[idx] = _DIGIT_BIT[value]
                pending_assign.append(idx)

        all_constraints_dirty = (1 << len(self._constraints)) - 1 if self._is_killer else 0

        unsolved = self._propagate(
            cands,
            grid,
            CELL_COUNT,
            pending_assign,
            self._all_houses_dirty_mask,
            all_constraints_dirty,
            state,
        )

        if unsolved == -1:
            return SolveStatus.UNSOLVABLE, (), state

        if unsolved == 0:
            state.solutions.append(tuple(grid))
            return SolveStatus.SOLVED_UNIQUE, tuple(state.solutions), state

        self._search(cands, grid, unsolved, state)

        solutions = tuple(state.solutions)
        if len(solutions) >= max_solutions:
            status = (
                SolveStatus.SOLVED_MULTIPLE if len(solutions) >= 2 else SolveStatus.SOLVED_UNIQUE
            )
        elif state.timed_out:
            status = SolveStatus.TIMEOUT
        elif len(solutions) == 0:
            status = SolveStatus.UNSOLVABLE
        elif len(solutions) == 1:
            status = SolveStatus.SOLVED_UNIQUE
        else:
            status = SolveStatus.SOLVED_MULTIPLE

        return status, solutions, state


# ---------------------------------------------------------------------------
# Public solver API
# ---------------------------------------------------------------------------


def _validate_solver_limits(
    *,
    max_solutions: int,
    timeout_seconds: float,
    max_nodes: int,
) -> None:
    """Validate numerical budget parameters passed to solver entry points."""
    if isinstance(max_solutions, bool) or not isinstance(max_solutions, int) or max_solutions < 1:
        msg = f"max_solutions must be an integer >= 1, got {max_solutions!r}."
        raise ValueError(msg)
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 1:
        msg = f"max_nodes must be an integer >= 1, got {max_nodes!r}."
        raise ValueError(msg)
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or math.isnan(timeout_seconds)
        or timeout_seconds < 0.0
    ):
        msg = f"timeout_seconds must be a non-negative finite number, got {timeout_seconds!r}."
        raise ValueError(msg)


def solve_puzzle(
    puzzle: SudokuPuzzle,
    *,
    max_solutions: int = 2,
    timeout_seconds: float = 5.0,
    max_nodes: int = 500_000,
    use_rule_of_45: bool = True,
) -> SolveResult:
    """Solve a Classic or Killer Sudoku puzzle using exact bitmask search.

    Validates ``puzzle`` via :func:`sudoku_engine.validation.assert_valid_puzzle`
    first, applies Naked Singles, Hidden Singles, Killer cage exact reachability
    pruning, locked cage digit eliminations, and optional Rule-of-45 virtual
    cage propagation, then runs deterministic MRV backtracking search up to
    ``max_solutions`` within ``timeout_seconds`` and ``max_nodes``.

    Args:
        puzzle: Immutable Classic or Killer ``SudokuPuzzle`` to solve.
        max_solutions: Maximum number of solutions to enumerate before halting
            (default ``2`` for uniqueness verification).
        timeout_seconds: Wall-clock time budget in seconds (default ``5.0``).
        max_nodes: Maximum search tree nodes to explore before returning
            ``SolveStatus.TIMEOUT`` (default ``500_000``).
        use_rule_of_45: Whether to derive and propagate Rule-of-45 virtual
            cages on Killer puzzles (default ``True``).

    Returns:
        Immutable :class:`SolveResult` containing the exact status, discovered
        solutions, and :class:`SolverTelemetry`.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
        ValueError: If ``max_solutions``, ``max_nodes``, or ``timeout_seconds``
            are outside their valid ranges.
    """
    _validate_solver_limits(
        max_solutions=max_solutions,
        timeout_seconds=timeout_seconds,
        max_nodes=max_nodes,
    )
    assert_valid_puzzle(puzzle)

    start_time = time.perf_counter()
    virtual_cages: tuple[VirtualCage, ...] = ()
    if puzzle.variant is PuzzleVariant.KILLER and use_rule_of_45:
        virtual_cages = derive_rule_of_45_cages(puzzle.cages)

    engine = _ExactSolver(puzzle, virtual_cages)
    status, solutions, state = engine.solve(
        puzzle,
        max_solutions=max_solutions,
        timeout_seconds=timeout_seconds,
        max_nodes=max_nodes,
        start_time=start_time,
    )

    elapsed_ms = (time.perf_counter() - start_time) * 1000.0
    telemetry = SolverTelemetry(
        elapsed_ms=elapsed_ms,
        nodes_explored=state.nodes_explored,
        backtracks=state.backtracks,
        propagation_steps=state.propagation_steps,
    )

    logger.debug(
        "Completed exact Sudoku solve",
        extra={
            "event": "exact_solve",
            "variant": str(puzzle.variant),
            "status": str(status),
            "solution_count": len(solutions),
            "use_rule_of_45": use_rule_of_45,
            "virtual_cage_count": len(virtual_cages),
            "elapsed_ms": round(elapsed_ms, 3),
            "nodes_explored": telemetry.nodes_explored,
            "backtracks": telemetry.backtracks,
            "propagation_steps": telemetry.propagation_steps,
        },
    )

    return SolveResult(
        status=status,
        solutions=solutions,
        telemetry=telemetry,
    )


def count_solutions(
    puzzle: SudokuPuzzle,
    *,
    limit: int = 2,
    timeout_seconds: float = 5.0,
    max_nodes: int = 500_000,
) -> SolveResult:
    """Count solutions of a Classic or Killer Sudoku puzzle up to ``limit``.

    Args:
        puzzle: Immutable Classic or Killer ``SudokuPuzzle`` to check.
        limit: Upper bound on the number of solutions to collect (default ``2``).
        timeout_seconds: Wall-clock time budget in seconds (default ``5.0``).
        max_nodes: Maximum search tree nodes to explore before timing out
            (default ``500_000``).

    Returns:
        Immutable :class:`SolveResult` with up to ``limit`` solutions.

    Raises:
        PuzzleValidationError: If ``puzzle`` fails structural validation.
        ValueError: If ``limit``, ``max_nodes``, or ``timeout_seconds`` are invalid.
    """
    return solve_puzzle(
        puzzle,
        max_solutions=limit,
        timeout_seconds=timeout_seconds,
        max_nodes=max_nodes,
        use_rule_of_45=True,
    )


def is_valid_solution(puzzle: SudokuPuzzle, grid: Sequence[int]) -> bool:
    """Verify that a solved 81-int grid satisfies every rule of ``puzzle``.

    Checks that ``grid`` has 81 strict integers in ``1..9``, preserves every
    non-zero given clue in ``puzzle.grid``, satisfies all Classic row, column,
    and 3x3 box uniqueness constraints, satisfies all active variant modifier
    houses and peer constraints (e.g., Diagonal, Anti-Knight, Anti-King),
    and—for Killer puzzles—obeys every cage's target sum and digit distinctness
    constraint.

    Args:
        puzzle: Reference Classic or Killer ``SudokuPuzzle``.
        grid: Candidate solved 81-element row-major sequence of digits.

    Returns:
        ``True`` if ``grid`` is a complete, valid solution to ``puzzle``;
        ``False`` otherwise.
    """
    if len(grid) != CELL_COUNT or len(puzzle.grid) != CELL_COUNT:
        return False

    if puzzle.variant is PuzzleVariant.CLASSIC and puzzle.cages:
        return False
    if puzzle.variant is PuzzleVariant.KILLER and not puzzle.cages:
        return False

    values: list[int] = []
    for idx, digit in enumerate(grid):
        if isinstance(digit, bool) or not isinstance(digit, int) or not (1 <= digit <= BOARD_SIZE):
            return False
        given = puzzle.grid[idx]
        if given != 0 and digit != given:
            return False
        values.append(digit)

    for house in build_houses(puzzle.modifiers):
        house_mask = 0
        for cell in house:
            house_mask |= _DIGIT_BIT[values[cell]]
        if house_mask != ALL_DIGITS_MASK:
            return False

    if puzzle.modifiers:
        peers = build_peer_table(puzzle.modifiers)
        for cell, digit in enumerate(values):
            for peer in peers[cell]:
                if peer > cell and values[peer] == digit:
                    return False

    if puzzle.variant is PuzzleVariant.KILLER:
        for cage in puzzle.cages:
            cage_mask = 0
            cage_sum = 0
            for coord in cage.cells:
                digit = values[coord.index]
                bit = _DIGIT_BIT[digit]
                if cage_mask & bit:
                    return False
                cage_mask |= bit
                cage_sum += digit
            if cage_sum != cage.target_sum:
                return False

    return True
