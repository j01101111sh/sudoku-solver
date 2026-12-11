"""Unit tests for human-style logical techniques, hints, and step replay."""

from __future__ import annotations

from collections.abc import Iterable

import pytest

from sudoku_engine.combinations import digits_to_mask
from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.logical_solver import (
    TECHNIQUE_WEIGHTS,
    _build_state,
    _find_box_line_reduction,
    _find_cage_splitting,
    _find_hidden_subset,
    _find_naked_cage_subset,
    _find_naked_subset,
    _find_pointing_pair,
    _find_x_wing,
    get_next_hint,
    replay_steps,
    solve_logically,
)
from sudoku_engine.models import (
    CELL_COUNT,
    CandidateElimination,
    CellCoord,
    CellPlacement,
    KillerCage,
    PuzzleVariant,
    SolveStep,
    SudokuPuzzle,
    TechniqueName,
)
from sudoku_engine.solver import is_valid_solution, solve_puzzle

# Verified Classic Sudoku puzzles spanning Easy -> Diabolical tiers.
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


def _grid_from_placements(placements: Iterable[tuple[int, int, int]]) -> tuple[int, ...]:
    """Build an 81-element grid tuple from ``(row, col, digit)`` triples."""
    grid = [0] * CELL_COUNT
    for row, col, digit in placements:
        grid[row * 9 + col] = digit
    return tuple(grid)


def _make_wikipedia_killer() -> SudokuPuzzle:
    """Construct the full-coverage 0-given Wikipedia Killer Sudoku puzzle."""
    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row, col) for row, col in coords),
            target_sum=sum(WIKIPEDIA_KILLER_SOLUTION[row * 9 + col] for row, col in coords),
        )
        for coords in WIKIPEDIA_KILLER_LAYOUT
    )
    return SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=cages)


def _make_easy_killer() -> SudokuPuzzle:
    """Construct a full-coverage 0-given Easy Killer puzzle with single-cell cages."""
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


# ---------------------------------------------------------------------------
# Dedicated unit tests for every single logical technique
# ---------------------------------------------------------------------------


def test_single_cell_cage_detection() -> None:
    """Verify SINGLE_CELL_CAGE places the cage target sum directly."""
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0),), target_sum=7),),
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.SINGLE_CELL_CAGE
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.SINGLE_CELL_CAGE]
    assert step.placements == (CellPlacement(CellCoord(0, 0), 7),)
    assert step.eliminations == ()
    assert step.highlight_cells == (CellCoord(0, 0),)
    assert step.highlight_cages == (0,)
    assert "R1C1" in step.explanation
    assert "7" in step.explanation
    assert replay_steps(puzzle, [step])[0] == 7


def test_naked_single_detection() -> None:
    """Verify NAKED_SINGLE detects an empty cell with only one remaining candidate."""
    grid = _grid_from_placements(
        [
            (0, 0, 1),
            (0, 1, 2),
            (0, 2, 3),
            (0, 3, 4),
            (0, 4, 5),
            (0, 5, 6),
            (0, 6, 7),
            (0, 7, 8),
        ]
    )
    puzzle = SudokuPuzzle(grid=grid, variant=PuzzleVariant.CLASSIC)
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.NAKED_SINGLE
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.NAKED_SINGLE]
    assert step.placements == (CellPlacement(CellCoord(0, 8), 9),)
    assert step.eliminations == ()
    assert step.highlight_cells == (CellCoord(0, 8),)
    assert step.highlight_cages == ()
    assert "R1C9" in step.explanation
    assert "9" in step.explanation
    assert replay_steps(puzzle, [step])[8] == 9


def test_cage_last_cell_detection() -> None:
    """Verify CAGE_LAST_CELL places the remaining sum in a cage with one empty cell."""
    grid = _grid_from_placements([(0, 0, 4), (0, 1, 2)])
    puzzle = SudokuPuzzle(
        grid=grid,
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)), target_sum=15),
        ),
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.CAGE_LAST_CELL
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.CAGE_LAST_CELL]
    assert step.placements == (CellPlacement(CellCoord(0, 2), 9),)
    assert step.eliminations == ()
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2))
    assert step.highlight_cages == (0,)
    assert "R1C3" in step.explanation
    assert "15" in step.explanation
    assert replay_steps(puzzle, [step])[2] == 9


def test_hidden_single_detection() -> None:
    """Verify HIDDEN_SINGLE detects a digit confined to a single cell of a box."""
    # Digit 5 is blocked from rows 1-2 and cols 1-2 of box 1, forcing it into R3C3.
    grid = _grid_from_placements(
        [
            (0, 4, 5),
            (1, 7, 5),
            (4, 0, 5),
            (7, 1, 5),
        ]
    )
    puzzle = SudokuPuzzle(grid=grid, variant=PuzzleVariant.CLASSIC)
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.HIDDEN_SINGLE
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.HIDDEN_SINGLE]
    assert step.placements == (CellPlacement(CellCoord(2, 2), 5),)
    assert step.eliminations == ()
    assert step.highlight_cells == (CellCoord(2, 2),)
    assert step.highlight_cages == ()
    assert "Hidden single" in step.explanation
    assert "R3C3" in step.explanation
    assert replay_steps(puzzle, [step])[2 * 9 + 2] == 5


def test_unique_cage_combination_detection() -> None:
    """Verify UNIQUE_CAGE_COMBINATION restricts a 2-cell sum-3 cage to {1, 2}."""
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=3),),
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.UNIQUE_CAGE_COMBINATION
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.UNIQUE_CAGE_COMBINATION]
    assert step.placements == ()
    assert step.eliminations == (
        CandidateElimination(CellCoord(0, 0), (3, 4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(0, 1), (3, 4, 5, 6, 7, 8, 9)),
    )
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 1))
    assert step.highlight_cages == (0,)
    assert "Unique cage combination" in step.explanation
    assert "1, 2" in step.explanation
    replay_steps(puzzle, [step])


def test_rule_of_45_single_outie_direct_placement() -> None:
    """Verify RULE_OF_45 directly places a single outie cell derived from row 1."""
    # Cages cover all of row 1 plus a single outie R2C9; cage sums total 45 + 6 = 51.
    cages = (
        KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)), target_sum=15),
        KillerCage(cells=(CellCoord(0, 3), CellCoord(0, 4), CellCoord(0, 5)), target_sum=15),
        KillerCage(
            cells=(CellCoord(0, 6), CellCoord(0, 7), CellCoord(0, 8), CellCoord(1, 8)),
            target_sum=21,
        ),
    )
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=cages,
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.RULE_OF_45
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.RULE_OF_45]
    assert step.placements == (CellPlacement(CellCoord(1, 8), 6),)
    assert step.eliminations == ()
    assert step.highlight_cells == (CellCoord(1, 8),)
    assert step.highlight_cages == (2,)
    assert "Rule of 45" in step.explanation
    assert "R2C9" in step.explanation
    assert replay_steps(puzzle, [step])[1 * 9 + 8] == 6


def test_rule_of_45_two_cell_distinct_virtual_cage_restriction() -> None:
    """Verify RULE_OF_45 restricts candidates on a 2-cell distinct outie virtual cage."""
    # Cages cover row 1 completely plus 2 outies in box 3 (R2C8, R2C9) summing to 3 -> {1, 2}.
    cages = (
        KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)), target_sum=15),
        KillerCage(cells=(CellCoord(0, 3), CellCoord(0, 4), CellCoord(0, 5)), target_sum=15),
        KillerCage(cells=(CellCoord(0, 6), CellCoord(0, 7), CellCoord(1, 7)), target_sum=12),
        KillerCage(cells=(CellCoord(0, 8), CellCoord(1, 8)), target_sum=6),
    )
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=cages,
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.RULE_OF_45
    assert step.placements == ()
    assert step.eliminations == (
        CandidateElimination(CellCoord(1, 7), (3, 4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(1, 8), (3, 4, 5, 6, 7, 8, 9)),
    )
    assert step.highlight_cells == (CellCoord(1, 7), CellCoord(1, 8))
    assert step.highlight_cages == (2, 3)
    assert "Rule of 45" in step.explanation
    replay_steps(puzzle, [step])


def test_cage_combination_pruning_detection() -> None:
    """Verify CAGE_COMBINATION_PRUNING prunes candidates against feasible combinations."""
    # 2-cell cage sum 5 has {1, 4} and {2, 3}; given 1 in row 1 rules out {1, 4}.
    grid = _grid_from_placements([(0, 8, 1)])
    puzzle = SudokuPuzzle(
        grid=grid,
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=5),),
        require_full_cage_coverage=False,
    )
    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.CAGE_COMBINATION_PRUNING
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.CAGE_COMBINATION_PRUNING]
    assert step.placements == ()
    assert step.eliminations == (
        CandidateElimination(CellCoord(0, 0), (4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(0, 1), (4, 5, 6, 7, 8, 9)),
    )
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 1))
    assert step.highlight_cages == (0,)
    assert "Cage combination pruning" in step.explanation
    assert "2, 3" in step.explanation
    replay_steps(puzzle, [step])


def test_pointing_pair_row_and_column_detection() -> None:
    """Verify POINTING_PAIR eliminates a locked box digit along its row or column."""
    # Row pointing pair: digit 7 in box 1 is restricted to R1C1 and R1C2 while box 3 keeps 7.
    row_grid = _grid_from_placements([(1, 4, 7), (2, 0, 2), (2, 1, 3), (2, 2, 4), (0, 2, 1)])
    row_puzzle = SudokuPuzzle(grid=row_grid, variant=PuzzleVariant.CLASSIC)
    row_step = get_next_hint(row_puzzle, allow_fallback=False)
    assert row_step is not None
    assert row_step.technique is TechniqueName.POINTING_PAIR
    assert row_step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.POINTING_PAIR]
    assert row_step.placements == ()
    assert row_step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 1))
    elim_coords = {elim.coord for elim in row_step.eliminations}
    assert elim_coords == {
        CellCoord(0, 6),
        CellCoord(0, 7),
        CellCoord(0, 8),
    }
    assert all(elim.digits == (7,) for elim in row_step.eliminations)
    assert "Pointing pair" in row_step.explanation
    replay_steps(row_puzzle, [row_step])

    # Column pointing pair: digit 7 in box 1 is restricted to R1C1 and R2C1 while box 7 keeps 7.
    col_puzzle = SudokuPuzzle(
        grid=_grid_from_placements([(4, 1, 7), (0, 2, 2), (1, 2, 3), (2, 2, 4), (2, 0, 1)]),
        variant=PuzzleVariant.CLASSIC,
    )
    col_state = _build_state(col_puzzle)
    col_step = _find_pointing_pair(col_state)
    assert col_step is not None
    assert col_step.technique is TechniqueName.POINTING_PAIR
    assert col_step.highlight_cells == (CellCoord(0, 0), CellCoord(1, 0))
    assert {elim.coord for elim in col_step.eliminations} == {
        CellCoord(6, 0),
        CellCoord(7, 0),
        CellCoord(8, 0),
    }
    assert "column 1" in col_step.explanation
    replay_steps(col_puzzle, [col_step])


def test_box_line_reduction_row_and_column_detection() -> None:
    """Verify BOX_LINE_REDUCTION eliminates line-locked candidates from the rest of a box."""
    # Row 1 has R1C4..R1C9 filled with 1..6, confining 9 in row 1 to box 1 (R1C1..R1C3).
    row_grid = _grid_from_placements(
        [(0, 3, 1), (0, 4, 2), (0, 5, 3), (0, 6, 4), (0, 7, 5), (0, 8, 6)]
    )
    row_puzzle = SudokuPuzzle(grid=row_grid, variant=PuzzleVariant.CLASSIC)
    row_step = get_next_hint(row_puzzle, allow_fallback=False)
    assert row_step is not None
    assert row_step.technique is TechniqueName.BOX_LINE_REDUCTION
    assert row_step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.BOX_LINE_REDUCTION]
    assert row_step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2))
    elim_coords = {elim.coord for elim in row_step.eliminations}
    assert elim_coords == {
        CellCoord(1, 0),
        CellCoord(1, 1),
        CellCoord(1, 2),
        CellCoord(2, 0),
        CellCoord(2, 1),
        CellCoord(2, 2),
    }
    assert all(elim.digits == (7,) for elim in row_step.eliminations)
    assert "Box-line reduction" in row_step.explanation
    replay_steps(row_puzzle, [row_step])

    # Column-based Box-line reduction on column 1 confined to box 1.
    col_grid = _grid_from_placements(
        [(3, 0, 1), (4, 0, 2), (5, 0, 3), (6, 0, 4), (7, 0, 5), (8, 0, 6)]
    )
    col_puzzle = SudokuPuzzle(grid=col_grid, variant=PuzzleVariant.CLASSIC)
    col_state = _build_state(col_puzzle)
    col_step = _find_box_line_reduction(col_state)
    assert col_step is not None
    assert col_step.technique is TechniqueName.BOX_LINE_REDUCTION
    assert col_step.highlight_cells == (CellCoord(0, 0), CellCoord(1, 0), CellCoord(2, 0))
    assert "column 1" in col_step.explanation
    replay_steps(col_puzzle, [col_step])


def test_naked_pair_detection() -> None:
    """Verify NAKED_PAIR eliminates pair digits from remaining cells in the house."""
    # R1C1 and R1C4 (different boxes) both have candidates {8, 9} due to 1..7 in cols 1 & 4.
    grid = _grid_from_placements(
        [
            (1, 0, 1),
            (2, 0, 2),
            (3, 0, 3),
            (4, 0, 4),
            (5, 0, 5),
            (6, 0, 6),
            (7, 0, 7),
            (1, 3, 2),
            (2, 3, 1),
            (3, 3, 4),
            (4, 3, 3),
            (5, 3, 6),
            (6, 3, 5),
            (8, 3, 7),
        ]
    )
    puzzle = SudokuPuzzle(grid=grid, variant=PuzzleVariant.CLASSIC)
    state = _build_state(puzzle)
    step = _find_naked_subset(state, 2)
    assert step is not None
    assert step.technique is TechniqueName.NAKED_PAIR
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.NAKED_PAIR]
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 3))
    elim_map = {elim.coord: elim.digits for elim in step.eliminations}
    assert elim_map[CellCoord(0, 1)] == (8, 9)
    assert elim_map[CellCoord(0, 8)] == (8, 9)
    assert "Naked pair" in step.explanation
    replay_steps(puzzle, [step])


def test_naked_triple_detection() -> None:
    """Verify NAKED_TRIPLE eliminates triple digits from other cells in the house."""
    puzzle = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    state = _build_state(puzzle)
    # Row 1: R1C1={1,2}, R1C4={2,3}, R1C7={1,3}; remaining cells in row 1 keep all 1..9.
    state.candidates[0] = digits_to_mask((1, 2))
    state.candidates[3] = digits_to_mask((2, 3))
    state.candidates[6] = digits_to_mask((1, 3))

    step = _find_naked_subset(state, 3)
    assert step is not None
    assert step.technique is TechniqueName.NAKED_TRIPLE
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.NAKED_TRIPLE]
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 3), CellCoord(0, 6))
    elim_coords = {elim.coord for elim in step.eliminations}
    assert elim_coords == {
        CellCoord(0, 1),
        CellCoord(0, 2),
        CellCoord(0, 4),
        CellCoord(0, 5),
        CellCoord(0, 7),
        CellCoord(0, 8),
    }
    assert all(elim.digits == (1, 2, 3) for elim in step.eliminations)
    assert "Naked triple" in step.explanation


def test_hidden_pair_detection() -> None:
    """Verify HIDDEN_PAIR strips extraneous candidates from the two locked cells."""
    puzzle = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    state = _build_state(puzzle)
    # In row 1, digits {1, 2} appear ONLY in R1C1 and R1C4 (which also carry {6,7,8,9}).
    mask_without_12 = digits_to_mask((3, 4, 5, 6, 7, 8, 9))
    for col in range(9):
        if col not in (0, 3):
            state.candidates[col] = mask_without_12

    step = _find_hidden_subset(state, 2)
    assert step is not None
    assert step.technique is TechniqueName.HIDDEN_PAIR
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.HIDDEN_PAIR]
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 3))
    assert step.eliminations == (
        CandidateElimination(CellCoord(0, 0), (3, 4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(0, 3), (3, 4, 5, 6, 7, 8, 9)),
    )
    assert "Hidden pair" in step.explanation


def test_hidden_triple_detection() -> None:
    """Verify HIDDEN_TRIPLE strips extraneous candidates from the three locked cells."""
    puzzle = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    state = _build_state(puzzle)
    # In row 1, digits {1, 2, 3} appear ONLY in R1C1, R1C4, R1C7 (each carries 2 of the 3 + 4..9).
    mask_4_to_9 = digits_to_mask((4, 5, 6, 7, 8, 9))
    for col in range(9):
        state.candidates[col] = mask_4_to_9
    state.candidates[0] = digits_to_mask((1, 2, 4, 5, 6, 7, 8, 9))
    state.candidates[3] = digits_to_mask((2, 3, 4, 5, 6, 7, 8, 9))
    state.candidates[6] = digits_to_mask((1, 3, 4, 5, 6, 7, 8, 9))

    step = _find_hidden_subset(state, 3)
    assert step is not None
    assert step.technique is TechniqueName.HIDDEN_TRIPLE
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.HIDDEN_TRIPLE]
    assert step.highlight_cells == (CellCoord(0, 0), CellCoord(0, 3), CellCoord(0, 6))
    assert step.eliminations == (
        CandidateElimination(CellCoord(0, 0), (4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(0, 3), (4, 5, 6, 7, 8, 9)),
        CandidateElimination(CellCoord(0, 6), (4, 5, 6, 7, 8, 9)),
    )
    assert "Hidden triple" in step.explanation


def test_naked_cage_subset_cross_house_and_shared_house() -> None:
    """Verify NAKED_CAGE_SUBSET eliminates from remaining cage cells and shared houses."""
    # L-shaped 3-cell cage spanning boxes 1 & 2: R1C3 (0,2), R1C4 (0,3), R2C4 (1,3).
    # R1C3 and R2C4 share NO row/col/box, yet hold {1, 2} -> eliminate {1, 2} from R1C4.
    cage = KillerCage(
        cells=(CellCoord(0, 2), CellCoord(0, 3), CellCoord(1, 3)),
        target_sum=10,
    )
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(cage,),
        require_full_cage_coverage=False,
    )
    state = _build_state(puzzle)
    state.candidates[2] = digits_to_mask((1, 2))
    state.candidates[12] = digits_to_mask((1, 2))
    state.candidates[3] = digits_to_mask((1, 2, 3, 4, 5, 6, 7))

    step = _find_naked_cage_subset(state)
    assert step is not None
    assert step.technique is TechniqueName.NAKED_CAGE_SUBSET
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.NAKED_CAGE_SUBSET]
    assert step.highlight_cells == (CellCoord(0, 2), CellCoord(1, 3))
    assert step.highlight_cages == (0,)
    assert step.eliminations == (CandidateElimination(CellCoord(0, 3), (1, 2)),)
    assert "Naked cage subset" in step.explanation

    # Also verify shared-house elimination when subset cells share row 1.
    state_shared = _build_state(puzzle)
    state_shared.candidates[2] = digits_to_mask((1, 2))
    state_shared.candidates[3] = digits_to_mask((1, 2))
    state_shared.candidates[12] = digits_to_mask((1, 2, 7))
    shared_step = _find_naked_cage_subset(state_shared)
    assert shared_step is not None
    shared_elim_coords = {elim.coord for elim in shared_step.eliminations}
    assert CellCoord(1, 3) in shared_elim_coords
    assert CellCoord(0, 0) in shared_elim_coords


def test_cage_splitting_candidate_forced_subsum() -> None:
    """Verify CAGE_SPLITTING uses a locked subset's forced sub-sum to prune rest of cage."""
    # 4-cell cage sum 17: {R1C3, R2C4} have {1, 2} (forced sum 3),
    # so {R1C4, R2C3} must sum to 14 ({5, 9} or {6, 8}), eliminating {3, 4, 7}.
    cage = KillerCage(
        cells=(CellCoord(0, 2), CellCoord(0, 3), CellCoord(1, 2), CellCoord(1, 3)),
        target_sum=17,
    )
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(cage,),
        require_full_cage_coverage=False,
    )
    state = _build_state(puzzle)
    state.candidates[2] = digits_to_mask((1, 2))
    state.candidates[12] = digits_to_mask((1, 2))
    state.candidates[3] = digits_to_mask((3, 4, 5, 6, 7, 8, 9))
    state.candidates[11] = digits_to_mask((3, 4, 5, 6, 7, 8, 9))

    step = _find_cage_splitting(state)
    assert step is not None
    assert step.technique is TechniqueName.CAGE_SPLITTING
    assert step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.CAGE_SPLITTING]
    assert step.highlight_cages == (0,)
    assert step.eliminations == (
        CandidateElimination(CellCoord(0, 3), (3, 4, 7)),
        CandidateElimination(CellCoord(1, 2), (3, 4, 7)),
    )
    assert "Cage splitting" in step.explanation
    assert "sub-sum 3" in step.explanation


def test_cage_splitting_via_rule_of_45_virtual_cage() -> None:
    """Verify CAGE_SPLITTING splits a real cage using a derived Rule-of-45 virtual cage."""
    # Row 1 cages cover R1C1..R1C7 (sum 35) + part of a 4-cell cage sticking into R1C8, R1C9.
    # Rule of 45 fixes (R1C8, R1C9) to sum 45 - 35 = 10; total 4-cell cage sum = 13,
    # forcing outie part (R2C8, R2C9) to sum 3 -> {1, 2}, eliminating 3..9 from R2C8, R2C9.
    cages = (
        KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)), target_sum=15),
        KillerCage(
            cells=(CellCoord(0, 3), CellCoord(0, 4), CellCoord(0, 5), CellCoord(0, 6)),
            target_sum=20,
        ),
        KillerCage(
            cells=(CellCoord(0, 7), CellCoord(0, 8), CellCoord(1, 7), CellCoord(1, 8)),
            target_sum=13,
        ),
    )
    puzzle = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=cages,
        require_full_cage_coverage=False,
    )
    state = _build_state(puzzle)
    step = _find_cage_splitting(state)
    assert step is not None
    assert step.technique is TechniqueName.CAGE_SPLITTING
    elim_map = {elim.coord: elim.digits for elim in step.eliminations}
    assert elim_map[CellCoord(1, 7)] == (3, 4, 5, 6, 7, 8, 9)
    assert elim_map[CellCoord(1, 8)] == (3, 4, 5, 6, 7, 8, 9)
    assert 2 in step.highlight_cages
    assert "Cage splitting" in step.explanation
    replay_steps(puzzle, [step])


def test_x_wing_row_and_column_detection() -> None:
    """Verify X_WING detects both row-based and column-based X-Wing patterns."""
    # Row-based X-Wing: digit 5 in rows 2 and 7 restricted to columns 2 and 8.
    puzzle = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    row_state = _build_state(puzzle)
    bit5 = 1 << 4
    for r in (1, 6):
        for c in range(9):
            if c not in (1, 7):
                row_state.candidates[r * 9 + c] &= ~bit5

    row_step = _find_x_wing(row_state)
    assert row_step is not None
    assert row_step.technique is TechniqueName.X_WING
    assert row_step.difficulty_weight == TECHNIQUE_WEIGHTS[TechniqueName.X_WING]
    assert row_step.highlight_cells == (
        CellCoord(1, 1),
        CellCoord(1, 7),
        CellCoord(6, 1),
        CellCoord(6, 7),
    )
    row_elim_coords = {elim.coord for elim in row_step.eliminations}
    expected_row_targets = {CellCoord(r, c) for r in range(9) if r not in (1, 6) for c in (1, 7)}
    assert row_elim_coords == expected_row_targets
    assert all(elim.digits == (5,) for elim in row_step.eliminations)
    assert "X-Wing of 5 in rows 2 and 7" in row_step.explanation

    # Column-based X-Wing: digit 5 in columns 2 and 8 restricted to rows 2 and 7.
    col_state = _build_state(puzzle)
    for c in (1, 7):
        for r in range(9):
            if r not in (1, 6):
                col_state.candidates[r * 9 + c] &= ~bit5

    col_step = _find_x_wing(col_state)
    assert col_step is not None
    assert col_step.technique is TechniqueName.X_WING
    assert col_step.highlight_cells == (
        CellCoord(1, 1),
        CellCoord(1, 7),
        CellCoord(6, 1),
        CellCoord(6, 7),
    )
    col_elim_coords = {elim.coord for elim in col_step.eliminations}
    expected_col_targets = {CellCoord(r, c) for r in (1, 6) for c in range(9) if c not in (1, 7)}
    assert col_elim_coords == expected_col_targets
    assert "X-Wing of 5 in columns 2 and 8" in col_step.explanation


def test_fallback_search_completes_stalled_diabolical_puzzle() -> None:
    """Verify FALLBACK_SEARCH unblocks a puzzle where human techniques stall."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_DIABOLICAL)

    stalled = solve_logically(puzzle, allow_fallback=False)
    assert not stalled.solved
    assert not stalled.used_backtracking
    assert all(step.technique is not TechniqueName.FALLBACK_SEARCH for step in stalled.steps)

    completed = solve_logically(puzzle, allow_fallback=True)
    exact = solve_puzzle(puzzle, max_solutions=2)
    assert exact.solution is not None
    assert completed.solved
    assert completed.used_backtracking
    assert any(step.technique is TechniqueName.FALLBACK_SEARCH for step in completed.steps)
    assert completed.final_grid == exact.solution
    assert replay_steps(puzzle, completed.steps) == exact.solution


# ---------------------------------------------------------------------------
# Full solve and replay soundness tests (Classic & Killer)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "raw_grid", "expect_fallback"),
    [
        ("easy", CLASSIC_EASY, False),
        ("medium", CLASSIC_MEDIUM, False),
        ("hard", CLASSIC_HARD, False),
        ("expert_xwing", CLASSIC_EXPERT_XWING, False),
        ("diabolical", CLASSIC_DIABOLICAL, True),
    ],
)
def test_classic_full_solve_and_replay_soundness(
    name: str,
    raw_grid: str,
    expect_fallback: bool,
) -> None:
    """Verify full logical solve and step replay match exact solutions on Classic puzzles."""
    puzzle = SudokuPuzzle.from_string(raw_grid)
    exact = solve_puzzle(puzzle, max_solutions=2)
    assert exact.is_unique and exact.solution is not None

    result = solve_logically(puzzle, allow_fallback=True)
    assert result.solved, f"Failed to solve {name}"
    assert result.used_backtracking is expect_fallback
    assert result.final_grid == exact.solution
    assert result.elapsed_ms >= 0.0
    assert is_valid_solution(puzzle, result.final_grid)
    assert replay_steps(puzzle, result.steps) == exact.solution

    if name == "expert_xwing":
        assert any(step.technique is TechniqueName.X_WING for step in result.steps)


def test_killer_full_solve_and_replay_soundness() -> None:
    """Verify full logical solve and step replay match exact solutions on Killer puzzles."""
    for killer_puzzle in (_make_easy_killer(), _make_wikipedia_killer()):
        exact = solve_puzzle(killer_puzzle, max_solutions=2)
        assert exact.is_unique and exact.solution == WIKIPEDIA_KILLER_SOLUTION

        result = solve_logically(killer_puzzle, allow_fallback=True)
        assert result.solved
        assert not result.used_backtracking
        assert result.final_grid == WIKIPEDIA_KILLER_SOLUTION
        assert is_valid_solution(killer_puzzle, result.final_grid)
        assert replay_steps(killer_puzzle, result.steps) == WIKIPEDIA_KILLER_SOLUTION


# ---------------------------------------------------------------------------
# get_next_hint tests
# ---------------------------------------------------------------------------


def test_get_next_hint_returns_single_step_without_leaking_board() -> None:
    """Verify get_next_hint returns only the single easiest step and never leaks future steps."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_EASY)
    hint = get_next_hint(puzzle, allow_fallback=False)
    assert hint is not None
    assert len(hint.placements) == 1
    assert hint.eliminations == ()
    assert hint.explanation

    # Applying the single hint changes exactly one cell on the board.
    after_one = replay_steps(puzzle, [hint])
    diff_count = sum(
        1 for before, after in zip(puzzle.grid, after_one, strict=True) if before != after
    )
    assert diff_count == 1


def test_get_next_hint_returns_none_when_already_solved() -> None:
    """Verify get_next_hint returns None and solve_logically emits 0 steps on solved boards."""
    classic_solved = SudokuPuzzle(
        grid=WIKIPEDIA_KILLER_SOLUTION,
        variant=PuzzleVariant.CLASSIC,
    )
    assert get_next_hint(classic_solved) is None
    result = solve_logically(classic_solved)
    assert result.solved
    assert result.steps == ()
    assert result.final_grid == WIKIPEDIA_KILLER_SOLUTION
    assert not result.used_backtracking

    killer_solved = SudokuPuzzle(
        grid=WIKIPEDIA_KILLER_SOLUTION,
        variant=PuzzleVariant.KILLER,
        cages=_make_wikipedia_killer().cages,
    )
    assert get_next_hint(killer_solved) is None


def test_get_next_hint_fallback_flag_on_stalled_board() -> None:
    """Verify get_next_hint respects allow_fallback when human techniques stall."""
    stalled_board = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    assert get_next_hint(stalled_board, allow_fallback=False) is None

    hint_with_fb = get_next_hint(stalled_board, allow_fallback=True)
    assert hint_with_fb is not None
    assert hint_with_fb.technique is TechniqueName.FALLBACK_SEARCH
    assert len(hint_with_fb.placements) == 1
    assert hint_with_fb.eliminations == ()
    assert hint_with_fb.placements[0].coord == CellCoord(0, 0)
    replay_steps(stalled_board, [hint_with_fb])

    # Also verify a stalled mid-game diabolical snapshot yields a valid single step.
    diabolical = SudokuPuzzle.from_string(CLASSIC_DIABOLICAL)
    stalled_result = solve_logically(diabolical, allow_fallback=False)
    stalled_puzzle = SudokuPuzzle(grid=stalled_result.final_grid, variant=PuzzleVariant.CLASSIC)
    mid_hint = get_next_hint(stalled_puzzle, allow_fallback=True)
    assert mid_hint is not None
    replay_steps(stalled_puzzle, [mid_hint])


# ---------------------------------------------------------------------------
# replay_steps validation and error handling tests
# ---------------------------------------------------------------------------


def test_replay_steps_rejects_invalid_placements_and_eliminations() -> None:
    """Verify replay_steps raises ValueError for every kind of invalid step."""
    puzzle = SudokuPuzzle.from_string(CLASSIC_EASY)

    # 1. Empty step (neither placements nor eliminations).
    empty_step = SolveStep(
        technique=TechniqueName.NAKED_SINGLE,
        difficulty_weight=2,
        placements=(),
        eliminations=(),
        highlight_cells=(),
        highlight_cages=(),
        explanation="No-op step.",
    )
    with pytest.raises(ValueError, match="neither placements nor eliminations"):
        replay_steps(puzzle, [empty_step])

    # 2. Placing on an already-filled cell (R1C1 = 5).
    filled_step = SolveStep(
        technique=TechniqueName.NAKED_SINGLE,
        difficulty_weight=2,
        placements=(CellPlacement(CellCoord(0, 0), 5),),
        eliminations=(),
        highlight_cells=(CellCoord(0, 0),),
        highlight_cages=(),
        explanation="Already filled.",
    )
    with pytest.raises(ValueError, match="already filled"):
        replay_steps(puzzle, [filled_step])

    # 3. Placing a digit conflicting with a peer (5 is already in row 1 at R1C1).
    conflict_step = SolveStep(
        technique=TechniqueName.NAKED_SINGLE,
        difficulty_weight=2,
        placements=(CellPlacement(CellCoord(0, 2), 5),),
        eliminations=(),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Peer conflict.",
    )
    with pytest.raises(ValueError, match="inconsistent"):
        replay_steps(puzzle, [conflict_step])

    # 4. Placing a digit previously eliminated from that cell.
    elim_step = SolveStep(
        technique=TechniqueName.POINTING_PAIR,
        difficulty_weight=12,
        placements=(),
        eliminations=(CandidateElimination(CellCoord(0, 2), (4,)),),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Eliminate 4.",
    )
    place_eliminated = SolveStep(
        technique=TechniqueName.NAKED_SINGLE,
        difficulty_weight=2,
        placements=(CellPlacement(CellCoord(0, 2), 4),),
        eliminations=(),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Place eliminated 4.",
    )
    with pytest.raises(ValueError, match="inconsistent"):
        replay_steps(puzzle, [elim_step, place_eliminated])

    # 5. Eliminating a digit from an already-filled cell.
    elim_filled = SolveStep(
        technique=TechniqueName.POINTING_PAIR,
        difficulty_weight=12,
        placements=(),
        eliminations=(CandidateElimination(CellCoord(0, 0), (5,)),),
        highlight_cells=(CellCoord(0, 0),),
        highlight_cages=(),
        explanation="Filled cell elimination.",
    )
    with pytest.raises(ValueError, match="already-filled"):
        replay_steps(puzzle, [elim_filled])

    # 6. Eliminating a digit not currently in candidates (5 is already eliminated from R1C3).
    elim_absent = SolveStep(
        technique=TechniqueName.POINTING_PAIR,
        difficulty_weight=12,
        placements=(),
        eliminations=(CandidateElimination(CellCoord(0, 2), (5,)),),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Absent candidate.",
    )
    with pytest.raises(ValueError, match="not a current candidate"):
        replay_steps(puzzle, [elim_absent])

    # 7. Eliminating all remaining candidates from R1C3 (candidates of R1C3 are {1, 2, 4}).
    wipe_step = SolveStep(
        technique=TechniqueName.POINTING_PAIR,
        difficulty_weight=12,
        placements=(),
        eliminations=(CandidateElimination(CellCoord(0, 2), (1, 2, 4)),),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Wipe out candidates.",
    )
    with pytest.raises(ValueError, match="wiped out all candidates"):
        replay_steps(puzzle, [wipe_step])

    # 8. Elimination with empty digits tuple.
    empty_digits_elim = SolveStep(
        technique=TechniqueName.POINTING_PAIR,
        difficulty_weight=12,
        placements=(),
        eliminations=(CandidateElimination(CellCoord(0, 2), ()),),
        highlight_cells=(CellCoord(0, 2),),
        highlight_cages=(),
        explanation="Empty digits.",
    )
    with pytest.raises(ValueError, match="specifies no digits"):
        replay_steps(puzzle, [empty_digits_elim])


def test_replay_steps_rejects_killer_cage_sum_violation() -> None:
    """Verify replay_steps raises ValueError when a placement violates Killer cage sum."""
    puzzle = SudokuPuzzle(
        grid=_grid_from_placements([(0, 0, 1)]),
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=3),),
        require_full_cage_coverage=False,
    )
    bad_sum_step = SolveStep(
        technique=TechniqueName.CAGE_LAST_CELL,
        difficulty_weight=3,
        placements=(CellPlacement(CellCoord(0, 1), 4),),
        eliminations=(),
        highlight_cells=(CellCoord(0, 1),),
        highlight_cages=(0,),
        explanation="Wrong cage sum.",
    )
    with pytest.raises(ValueError, match="inconsistent"):
        replay_steps(puzzle, [bad_sum_step])


def test_logical_solver_handles_unsolvable_and_invalid_puzzles() -> None:
    """Verify invalid puzzles raise PuzzleValidationError and unsolvable puzzles return False."""
    invalid_grid = _grid_from_placements([(0, 0, 1), (0, 1, 1)])
    invalid_puzzle = SudokuPuzzle(grid=invalid_grid, variant=PuzzleVariant.CLASSIC)
    with pytest.raises(PuzzleValidationError):
        solve_logically(invalid_puzzle)
    with pytest.raises(PuzzleValidationError):
        get_next_hint(invalid_puzzle)
    with pytest.raises(PuzzleValidationError):
        replay_steps(invalid_puzzle, [])

    # Structurally valid Classic puzzle with zero candidates at R1C1 (1..9 placed in peers).
    unsolvable_grid = _grid_from_placements(
        [
            (0, 1, 1),
            (0, 2, 2),
            (0, 3, 3),
            (0, 4, 4),
            (0, 5, 5),
            (1, 0, 6),
            (2, 0, 7),
            (3, 0, 8),
            (4, 0, 9),
        ]
    )
    unsolvable = SudokuPuzzle(grid=unsolvable_grid, variant=PuzzleVariant.CLASSIC)
    result = solve_logically(unsolvable, allow_fallback=True)
    assert not result.solved
    assert get_next_hint(unsolvable, allow_fallback=True) is None
