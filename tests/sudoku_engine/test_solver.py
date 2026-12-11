"""Comprehensive unit tests for the exact Classic and Killer Sudoku solver."""

from __future__ import annotations

import logging
import sys

import pytest

from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.models import (
    ALL_DIGITS_MASK,
    CELL_COUNT,
    FULL_BOARD_SUM,
    CellCoord,
    KillerCage,
    PuzzleVariant,
    SolveStatus,
    SudokuPuzzle,
)
from sudoku_engine.solver import (
    ALL_HOUSES,
    BOX_CELLS,
    CELL_PEER_SETS,
    CELL_PEERS,
    COL_CELLS,
    ROW_CELLS,
    VirtualCage,
    count_solutions,
    derive_rule_of_45_cages,
    is_valid_solution,
    solve_puzzle,
)
from sudoku_engine.validation import validate_puzzle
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
    build_killer_puzzle,
)

# ---------------------------------------------------------------------------
# Board geometry invariants
# ---------------------------------------------------------------------------


def test_board_geometry_houses_cover_all_81_cells() -> None:
    """Verify ROW_CELLS, COL_CELLS, BOX_CELLS, and ALL_HOUSES geometry invariants."""
    assert len(ROW_CELLS) == 9
    assert len(COL_CELLS) == 9
    assert len(BOX_CELLS) == 9
    assert ALL_HOUSES == ROW_CELLS + COL_CELLS + BOX_CELLS
    assert len(ALL_HOUSES) == 27

    for group in (ROW_CELLS, COL_CELLS, BOX_CELLS):
        flattened = [cell for house in group for cell in house]
        assert len(flattened) == CELL_COUNT
        assert set(flattened) == set(range(CELL_COUNT))
        for house in group:
            assert len(house) == 9
            assert len(set(house)) == 9

    # Spot-check box 0 and box 8 indices.
    assert BOX_CELLS[0] == (0, 1, 2, 9, 10, 11, 18, 19, 20)
    assert BOX_CELLS[8] == (60, 61, 62, 69, 70, 71, 78, 79, 80)


def test_board_geometry_peers_are_symmetric_and_size_20() -> None:
    """Verify every cell has exactly 20 symmetric peers matching CELL_PEER_SETS."""
    assert len(CELL_PEERS) == CELL_COUNT
    assert len(CELL_PEER_SETS) == CELL_COUNT

    for cell in range(CELL_COUNT):
        peers = CELL_PEERS[cell]
        peer_set = CELL_PEER_SETS[cell]
        assert len(peers) == 20
        assert len(peer_set) == 20
        assert peers == tuple(sorted(peer_set))
        assert cell not in peer_set
        for peer in peers:
            assert cell in CELL_PEER_SETS[peer]


# ---------------------------------------------------------------------------
# Rule-of-45 virtual cage derivation
# ---------------------------------------------------------------------------


def test_derive_rule_of_45_cages_empty_input() -> None:
    """Verify deriving Rule-of-45 virtual cages from an empty sequence returns ()."""
    assert derive_rule_of_45_cages(()) == ()


def test_derive_rule_of_45_single_innie_and_single_outie() -> None:
    """Verify exact single-cell innie and single-cell outie derivation on Row 1."""
    # Row 0 has three contained cages summing to 39 plus one cage crossing to (1, 8)
    # with sum 11 -> innie (0, 8) must equal 45 - 39 = 6, outie (1, 8) must equal 5.
    cages = (
        KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=10),
        KillerCage(cells=(CellCoord(0, 2), CellCoord(0, 3), CellCoord(0, 4)), target_sum=15),
        KillerCage(cells=(CellCoord(0, 5), CellCoord(0, 6), CellCoord(0, 7)), target_sum=14),
        KillerCage(cells=(CellCoord(0, 8), CellCoord(1, 8)), target_sum=11),
    )

    virtual_cages = derive_rule_of_45_cages(cages)
    innie = VirtualCage(cells=(8,), target_sum=6, is_distinct=True, source="row 1 innies")
    outie = VirtualCage(cells=(17,), target_sum=5, is_distinct=True, source="row 1 outies")

    assert innie in virtual_cages
    assert outie in virtual_cages


def test_derive_rule_of_45_partial_coverage_never_emits_unsound_outies() -> None:
    """Verify partial-coverage regions emit innies only and skip unsound outies."""
    # Row 0 leaves (0, 7) and (0, 8) uncovered, while (0, 6)+(1, 6) crosses out.
    # Innies = {(0, 6), (0, 7), (0, 8)} summing to 45 - 25 = 20 is still sound,
    # whereas outies cannot be computed because Row 0 is not fully covered by cages.
    cages = (
        KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)), target_sum=12),
        KillerCage(cells=(CellCoord(0, 3), CellCoord(0, 4), CellCoord(0, 5)), target_sum=13),
        KillerCage(cells=(CellCoord(0, 6), CellCoord(1, 6)), target_sum=11),
    )

    virtual_cages = derive_rule_of_45_cages(cages)
    assert any(
        vc.cells == (6, 7, 8) and vc.target_sum == 20 and vc.is_distinct for vc in virtual_cages
    )
    assert not any(vc.source == "row 1 outies" for vc in virtual_cages)


def test_derive_rule_of_45_marks_multi_house_virtual_cages_non_distinct_and_preserves_repeats() -> (
    None
):
    """Verify multi-house virtual cages allow repeated digits and never lose valid solutions."""
    # Use CLASSIC_EASY_SOLUTION where R3C1 (idx 18) == 1 and R2C4 (idx 12) == 1!
    # Construct a valid full 81-cell Killer puzzle where Box 1's outies into
    # different houses/cages are two cells holding the SAME digit (1 + 1 = 2)!
    sol = CLASSIC_EASY_SOLUTION
    assert sol[CellCoord(2, 0).index] == 1  # Box 0, Row 2, Col 0
    assert sol[CellCoord(1, 3).index] == 1  # Box 1, Row 1, Col 3
    # Actually let's use Box 0 outies: (0, 3) has sol=6, (3, 0) has sol=8 -> let's find two
    # outies of Box 0 (one in col 3 rows 0..2, one in row 3 cols 0..2) with the SAME digit!
    # In CLASSIC_EASY_SOLUTION:
    # (0, 3) = 6, (1, 3) = 1, (2, 3) = 3
    # (3, 0) = 8, (3, 1) = 5, (3, 2) = 9
    # Let's check Box 1 (rows 0..2, cols 3..5) outies into col 2 and row 3:
    # (1, 2) = 2, (3, 5) = 1; (0, 2) = 4, (3, 4) = 6; (2, 2) = 8, (3, 3) = 7
    # Check Box 0 (rows 0..2, cols 0..2) outies into (0, 3)=6 and (3, 0)=8 vs
    # Box 2 (rows 0..2, cols 6..8): (1, 5)=5, (3, 8)=3; (2, 5)=2, (3, 7)=2 !!
    assert sol[CellCoord(2, 5).index] == 2  # Row 2, Col 5, Box 1
    assert sol[CellCoord(3, 7).index] == 2  # Row 3, Col 7, Box 5

    # Partition Box 2 (rows 0..2, cols 6..8) with:
    # - Cage A crossing left: (2, 6) + (2, 5)
    # - Cage B crossing down: (2, 7) + (3, 7)
    # - All remaining 7 cells of Box 2 contained inside Box 2!
    # Then Box 2's outies are EXACTLY {(2, 5), (3, 7)} (cells 23 and 34),
    # which lie in different rows, different cols, different boxes, and different cages,
    # and BOTH hold digit 2 (sum = 4)!
    cages_specs: list[tuple[tuple[tuple[int, int], ...], int]] = [
        (((0, 6), (0, 7), (0, 8)), sol[6] + sol[7] + sol[8]),
        (((1, 6), (1, 7)), sol[15] + sol[16]),
        (((1, 8), (2, 8)), sol[17] + sol[26]),
        (((2, 5), (2, 6)), sol[23] + sol[24]),
        (((2, 7), (3, 7)), sol[25] + sol[34]),
    ]
    covered = {CellCoord(r, c).index for coords, _ in cages_specs for r, c in coords}
    for idx in range(CELL_COUNT):
        if idx not in covered:
            coord = CellCoord.from_index(idx)
            cages_specs.append((((coord.row, coord.col),), sol[idx]))

    puzzle = build_killer_puzzle(cages_specs)
    assert validate_puzzle(puzzle) == ()

    virtual_cages = derive_rule_of_45_cages(puzzle.cages)
    matching = [vc for vc in virtual_cages if vc.cells == (23, 34)]
    assert len(matching) == 1
    assert matching[0].target_sum == 4
    assert matching[0].is_distinct is False

    # Solver with Rule-of-45 enabled MUST still find the exact solution where both cells are 2!
    res = solve_puzzle(puzzle, max_solutions=2, use_rule_of_45=True)
    assert res.status is SolveStatus.SOLVED_UNIQUE
    assert res.solution == sol


@pytest.mark.parametrize(("name", "puzzle", "expected_solution"), UNIQUE_KILLER_FIXTURES)
def test_derive_rule_of_45_virtual_cages_sound_on_all_killer_fixtures(
    name: str,
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
) -> None:
    """Verify every Rule-of-45 virtual cage matches the true solution sum and distinctness."""
    virtual_cages = derive_rule_of_45_cages(puzzle.cages)
    assert virtual_cages, f"{name} should yield Rule-of-45 virtual cages"

    original_cell_sets = {frozenset(coord.index for coord in cage.cells) for cage in puzzle.cages}
    seen_keys: set[tuple[tuple[int, ...], int, bool]] = set()

    for vc in virtual_cages:
        assert 1 <= len(vc.cells) <= 4
        assert vc.cells == tuple(sorted(vc.cells))
        assert frozenset(vc.cells) not in original_cell_sets
        assert vc.source

        key = (vc.cells, vc.target_sum, vc.is_distinct)
        assert key not in seen_keys
        seen_keys.add(key)

        actual_digits = [expected_solution[cell] for cell in vc.cells]
        assert sum(actual_digits) == vc.target_sum
        if vc.is_distinct:
            assert len(set(actual_digits)) == len(actual_digits)


def test_killer_hard_derives_both_distinct_and_non_distinct_virtual_cages() -> None:
    """Verify KILLER_HARD_ZERO_GIVENS exercises both distinct and non-distinct virtual cages."""
    virtual_cages = derive_rule_of_45_cages(KILLER_HARD_ZERO_GIVENS.cages)
    assert any(vc.is_distinct for vc in virtual_cages)
    assert any(not vc.is_distinct for vc in virtual_cages)
    assert any(vc.source.startswith(("rows ", "cols ", "boxes ")) for vc in virtual_cages)


def test_derive_rule_of_45_three_cell_non_distinct_virtual_cage_allows_repeats() -> None:
    """Verify 3-cell non-distinct virtual cages allow repeated digits without losing solutions."""
    # In CLASSIC_EASY_SOLUTION:
    # (2, 5)=2 (R3C6, Box 2), (3, 7)=2 (R4C8, Box 6), (3, 8)=3 (R4C9, Box 6).
    # Partition Box 2 (rows 0..2, cols 6..8) so its outies are {(2, 5), (3, 7), (3, 8)}
    # summing to 2 + 2 + 3 = 7, spanning multiple houses and cages -> is_distinct=False!
    sol = CLASSIC_EASY_SOLUTION
    cages_specs: list[tuple[tuple[tuple[int, int], ...], int]] = [
        (((0, 6), (0, 7), (0, 8)), sol[6] + sol[7] + sol[8]),
        (((1, 6), (1, 7), (1, 8)), sol[15] + sol[16] + sol[17]),
        (((2, 5), (2, 6)), sol[23] + sol[24]),
        (((2, 7), (3, 7)), sol[25] + sol[34]),
        (((2, 8), (3, 8)), sol[26] + sol[35]),
    ]
    covered = {CellCoord(r, c).index for coords, _ in cages_specs for r, c in coords}
    for idx in range(CELL_COUNT):
        if idx not in covered:
            coord = CellCoord.from_index(idx)
            cages_specs.append((((coord.row, coord.col),), sol[idx]))

    puzzle = build_killer_puzzle(cages_specs)
    assert validate_puzzle(puzzle) == ()

    virtual_cages = derive_rule_of_45_cages(puzzle.cages)
    target_vc = [vc for vc in virtual_cages if vc.cells == (23, 34, 35)]
    assert len(target_vc) == 1
    assert target_vc[0].target_sum == 7
    assert target_vc[0].is_distinct is False

    # Clear the 3 outie cells + their cage partners so the 3-cell non-distinct constraint runs.
    res = solve_puzzle(puzzle, max_solutions=2, use_rule_of_45=True)
    assert res.status is SolveStatus.SOLVED_UNIQUE
    assert res.solution == sol


def _is_tracing_active() -> bool:
    """Return True when a Python tracer or coverage monitor is attached."""
    if sys.gettrace() is not None:
        return True
    monitoring = getattr(sys, "monitoring", None)
    if monitoring is not None:
        return monitoring.get_tool(monitoring.COVERAGE_ID) is not None
    return False


# ---------------------------------------------------------------------------
# Classic Sudoku solver tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "puzzle", "expected_solution"), UNIQUE_CLASSIC_FIXTURES)
def test_classic_unique_fixtures_solve_exactly_and_quickly(
    name: str,
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
) -> None:
    """Verify every curated Classic fixture validates and solves uniquely to its ground truth."""
    assert validate_puzzle(puzzle) == (), f"{name} failed structural validation"

    result = solve_puzzle(puzzle, max_solutions=2)
    assert result.status is SolveStatus.SOLVED_UNIQUE
    assert result.is_unique is True
    assert result.solution_count == 1
    assert result.solution == expected_solution
    assert is_valid_solution(puzzle, expected_solution)
    assert result.telemetry.nodes_explored >= 1
    assert result.telemetry.elapsed_ms >= 0.0

    # Enforce <50ms on typical hard puzzles under normal execution (scaled under coverage tracing).
    scale = 12.0 if _is_tracing_active() else 1.0
    budget_ms = (150.0 if name == "classic_inkala" else 50.0) * scale
    assert result.telemetry.elapsed_ms < budget_ms


def test_classic_17_clue_has_exactly_17_givens() -> None:
    """Verify CLASSIC_17_CLUE fixture genuinely contains exactly 17 given clues."""
    given_count = sum(1 for value in CLASSIC_17_CLUE.grid if value != 0)
    assert given_count == 17


def test_classic_empty_board_and_multi_solution_counting() -> None:
    """Verify empty boards and multi-solution Classic puzzles respect max_solutions and limit."""
    empty = SudokuPuzzle()
    res_empty = solve_puzzle(empty, max_solutions=2)
    assert res_empty.status is SolveStatus.SOLVED_MULTIPLE
    assert res_empty.is_unique is False
    assert res_empty.solution_count == 2
    assert res_empty.solutions[0] != res_empty.solutions[1]
    assert all(is_valid_solution(empty, sol) for sol in res_empty.solutions)

    assert validate_puzzle(CLASSIC_MULTI_SOLUTION) == ()
    res_two = solve_puzzle(CLASSIC_MULTI_SOLUTION, max_solutions=2)
    assert res_two.status is SolveStatus.SOLVED_MULTIPLE
    assert res_two.solution_count == 2
    assert len(set(res_two.solutions)) == 2
    assert all(is_valid_solution(CLASSIC_MULTI_SOLUTION, sol) for sol in res_two.solutions)

    res_five = count_solutions(CLASSIC_MULTI_SOLUTION, limit=5)
    assert res_five.status is SolveStatus.SOLVED_MULTIPLE
    assert res_five.solution_count == 5
    assert len(set(res_five.solutions)) == 5
    assert all(is_valid_solution(CLASSIC_MULTI_SOLUTION, sol) for sol in res_five.solutions)

    res_one = solve_puzzle(CLASSIC_MULTI_SOLUTION, max_solutions=1)
    assert res_one.solution_count == 1
    assert res_one.solution is not None
    assert is_valid_solution(CLASSIC_MULTI_SOLUTION, res_one.solution)


def test_classic_already_solved_grid() -> None:
    """Verify a completely filled valid Classic board solves in 1 node with 0 backtracks."""
    solved_puzzle = SudokuPuzzle(grid=CLASSIC_EASY_SOLUTION, variant=PuzzleVariant.CLASSIC)
    result = solve_puzzle(solved_puzzle)
    assert result.status is SolveStatus.SOLVED_UNIQUE
    assert result.solution == CLASSIC_EASY_SOLUTION
    assert result.telemetry.nodes_explored == 1
    assert result.telemetry.backtracks == 0


def test_classic_unsolvable_returns_unsolvable_status() -> None:
    """Verify a structurally valid but contradictory Classic puzzle returns UNSOLVABLE."""
    assert validate_puzzle(CLASSIC_UNSOLVABLE) == ()
    result = solve_puzzle(CLASSIC_UNSOLVABLE, max_solutions=2)
    assert result.status is SolveStatus.UNSOLVABLE
    assert result.is_unique is False
    assert result.solution is None
    assert result.solutions == ()
    assert result.solution_count == 0


def test_solver_timeout_and_max_nodes_limits() -> None:
    """Verify max_nodes and timeout_seconds halt search cleanly with SolveStatus.TIMEOUT."""
    node_limited = solve_puzzle(CLASSIC_INKALA, max_nodes=5, timeout_seconds=5.0)
    assert node_limited.status is SolveStatus.TIMEOUT
    assert node_limited.telemetry.nodes_explored <= 5

    zero_budget = solve_puzzle(CLASSIC_INKALA, timeout_seconds=0.0)
    assert zero_budget.status is SolveStatus.TIMEOUT
    assert zero_budget.solutions == ()

    empty_count_limited = count_solutions(SudokuPuzzle(), limit=10_000, max_nodes=12)
    assert empty_count_limited.status is SolveStatus.TIMEOUT
    assert empty_count_limited.telemetry.nodes_explored <= 12


def test_solver_rejects_invalid_puzzle_and_invalid_limits() -> None:
    """Verify invalid puzzles raise PuzzleValidationError and bad budgets raise ValueError."""
    bad_classic = SudokuPuzzle.from_string("55" + "0" * 79)
    with pytest.raises(PuzzleValidationError):
        solve_puzzle(bad_classic)

    bad_killer = SudokuPuzzle(
        grid=(0,) * CELL_COUNT,
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0),), target_sum=5),),
        require_full_cage_coverage=True,
    )
    with pytest.raises(PuzzleValidationError):
        count_solutions(bad_killer)

    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, max_solutions=0)
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, max_solutions=True)
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, max_nodes=0)
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, max_nodes=False)
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, timeout_seconds=-0.1)
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, timeout_seconds=float("nan"))
    with pytest.raises(ValueError):
        solve_puzzle(CLASSIC_EASY, timeout_seconds=True)


def test_solver_emits_structured_debug_telemetry_log(caplog: pytest.LogCaptureFixture) -> None:
    """Verify solve_puzzle logs structured DEBUG telemetry via logging.getLogger."""
    with caplog.at_level(logging.DEBUG, logger="sudoku_engine.solver"):
        result = solve_puzzle(CLASSIC_MEDIUM)

    assert result.status is SolveStatus.SOLVED_UNIQUE
    records = [rec for rec in caplog.records if getattr(rec, "event", None) == "exact_solve"]
    assert len(records) == 1
    record = records[0]
    assert getattr(record, "variant", None) == PuzzleVariant.CLASSIC.value
    assert getattr(record, "status", None) == SolveStatus.SOLVED_UNIQUE.value
    assert getattr(record, "nodes_explored", None) == result.telemetry.nodes_explored


# ---------------------------------------------------------------------------
# Killer Sudoku solver tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "puzzle", "expected_solution"), UNIQUE_KILLER_FIXTURES)
def test_killer_unique_fixtures_solve_identically_with_and_without_rule_of_45(
    name: str,
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
) -> None:
    """Verify every unique Killer fixture validates and solves identically under both R45 modes."""
    assert validate_puzzle(puzzle) == (), f"{name} failed structural validation"
    assert sum(cage.target_sum for cage in puzzle.cages) == FULL_BOARD_SUM

    res_r45 = solve_puzzle(puzzle, max_solutions=2, use_rule_of_45=True)
    res_no45 = solve_puzzle(puzzle, max_solutions=2, use_rule_of_45=False)

    assert res_r45.status is SolveStatus.SOLVED_UNIQUE
    assert res_r45.is_unique is True
    assert res_r45.solution == expected_solution
    assert is_valid_solution(puzzle, expected_solution)

    assert res_no45.status is SolveStatus.SOLVED_UNIQUE
    assert res_no45.solution == expected_solution
    assert res_r45.telemetry.nodes_explored <= res_no45.telemetry.nodes_explored


def test_killer_zero_given_fixtures_have_zero_givens_and_rule_of_45_prunes_nodes() -> None:
    """Verify 0-given Killer fixtures have 0 clues and Rule-of-45 strictly reduces search nodes."""
    assert all(value == 0 for value in KILLER_EASY_ZERO_GIVENS.grid)
    assert all(value == 0 for value in KILLER_HARD_ZERO_GIVENS.grid)
    assert any(cage.size == 1 for cage in KILLER_EASY_ZERO_GIVENS.cages)
    assert all(cage.size >= 2 for cage in KILLER_HARD_ZERO_GIVENS.cages)

    res_r45 = solve_puzzle(KILLER_HARD_ZERO_GIVENS, max_solutions=2, use_rule_of_45=True)
    res_no45 = solve_puzzle(KILLER_HARD_ZERO_GIVENS, max_solutions=2, use_rule_of_45=False)

    assert res_r45.status is SolveStatus.SOLVED_UNIQUE
    assert res_no45.status is SolveStatus.SOLVED_UNIQUE
    assert res_r45.solution == KILLER_HARD_ZERO_GIVENS_SOLUTION
    assert res_no45.solution == KILLER_HARD_ZERO_GIVENS_SOLUTION
    assert res_r45.telemetry.nodes_explored < res_no45.telemetry.nodes_explored


def test_killer_cross_box_cage_enforces_distinctness_across_boxes() -> None:
    """Verify cross-box Killer cages reject duplicate digits even across different 3x3 boxes."""
    # Start from CLASSIC_EASY_SOLUTION, clear four cells in a cross-box 2x2 L-cage:
    # (2, 2)=8, (2, 3)=3, (3, 2)=9, (3, 3)=7 -> distinct digits {3, 7, 8, 9}, sum 27.
    # Also test a partial-coverage 2-cell cross-box cage [(2, 2), (2, 3)] summing to 11.
    sol = CLASSIC_EASY_SOLUTION
    grid = list(sol)
    for coord in (CellCoord(2, 2), CellCoord(2, 3), CellCoord(3, 2), CellCoord(3, 3)):
        grid[coord.index] = 0

    puzzle = SudokuPuzzle(
        grid=tuple(grid),
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(
                cells=(CellCoord(2, 2), CellCoord(2, 3), CellCoord(3, 2), CellCoord(3, 3)),
                target_sum=27,
            ),
        ),
        require_full_cage_coverage=False,
    )
    assert validate_puzzle(puzzle) == ()
    result = solve_puzzle(puzzle, max_solutions=2)
    assert result.status is SolveStatus.SOLVED_UNIQUE
    assert result.solution == sol

    # Now construct a 3-cell cross-box L-cage where Classic rules allow (2, 5)=2 and (3, 6)=2
    # to hold the same digit, while Killer cage distinctness forbids it!
    # In CLASSIC_EASY_SOLUTION: (2, 5)=2, (2, 6)=5, (3, 6)=4 -> sum=11.
    # If we require a cross-box cage {(2, 5), (2, 6), (3, 6)} to have sum=9 while fixing
    # all other 78 cells, the only Classic completion is (2, 5)=2, (2, 6)=5, (3, 6)=4 (sum 11 != 9)
    # -> UNSOLVABLE!
    grid2 = list(sol)
    for coord in (CellCoord(2, 5), CellCoord(2, 6), CellCoord(3, 6)):
        grid2[coord.index] = 0
    bad_sum_puzzle = SudokuPuzzle(
        grid=tuple(grid2),
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(
                cells=(CellCoord(2, 5), CellCoord(2, 6), CellCoord(3, 6)),
                target_sum=9,
            ),
        ),
        require_full_cage_coverage=False,
    )
    assert validate_puzzle(bad_sum_puzzle) == ()
    assert solve_puzzle(bad_sum_puzzle).status is SolveStatus.UNSOLVABLE


def test_killer_large_cage_bipartite_reachability_pruning() -> None:
    """Verify exact bipartite GAC pruning handles 5-cell and 6-cell cages accurately."""
    # Take CLASSIC_EASY_SOLUTION and group a contiguous 6-cell snake in rows 0-1
    # (all distinct digits: (0,0)=5, (0,1)=3, (0,2)=4, (1,2)=2, (1,1)=7, (1,0)=6 -> sum 27).
    sol = CLASSIC_EASY_SOLUTION
    snake = (
        CellCoord(0, 0),
        CellCoord(0, 1),
        CellCoord(0, 2),
        CellCoord(1, 0),
        CellCoord(1, 1),
        CellCoord(1, 2),
    )
    grid = list(sol)
    for coord in snake:
        grid[coord.index] = 0
    # Leave Row 0 and Row 1 cols 3..8 filled, clear a few cells in col 0..2 so the
    # 6-cell cage interacts non-trivially with Classic houses.
    for coord in (CellCoord(2, 0), CellCoord(2, 1), CellCoord(2, 2)):
        grid[coord.index] = 0

    puzzle = SudokuPuzzle(
        grid=tuple(grid),
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=snake, target_sum=27),),
        require_full_cage_coverage=False,
    )
    assert validate_puzzle(puzzle) == ()
    res = solve_puzzle(puzzle, max_solutions=5)
    assert res.status is SolveStatus.SOLVED_UNIQUE
    assert res.solution == sol


def test_killer_multi_solution_and_partial_givens_interaction() -> None:
    """Verify KILLER_MULTI_SOLUTION has >= 5 solutions while KILLER_PARTIAL_GIVENS is unique."""
    assert validate_puzzle(KILLER_MULTI_SOLUTION) == ()
    res_multi = count_solutions(KILLER_MULTI_SOLUTION, limit=5)
    assert res_multi.status is SolveStatus.SOLVED_MULTIPLE
    assert res_multi.solution_count == 5
    assert len(set(res_multi.solutions)) == 5
    assert all(is_valid_solution(KILLER_MULTI_SOLUTION, sol) for sol in res_multi.solutions)

    # Adding the 5 givens in KILLER_PARTIAL_GIVENS collapses the solution space to 1.
    assert KILLER_PARTIAL_GIVENS.cages == KILLER_MULTI_SOLUTION.cages
    assert sum(1 for v in KILLER_PARTIAL_GIVENS.grid if v != 0) == 5
    res_partial = solve_puzzle(KILLER_PARTIAL_GIVENS, max_solutions=2)
    assert res_partial.status is SolveStatus.SOLVED_UNIQUE
    assert res_partial.solution == KILLER_PARTIAL_GIVENS_SOLUTION


def test_killer_unsolvable_sum_conflict_returns_unsolvable() -> None:
    """Verify structurally valid Killer sum conflict returns UNSOLVABLE under both R45 modes."""
    assert validate_puzzle(KILLER_UNSOLVABLE) == ()
    assert sum(cage.target_sum for cage in KILLER_UNSOLVABLE.cages) == FULL_BOARD_SUM

    res_r45 = solve_puzzle(KILLER_UNSOLVABLE, use_rule_of_45=True)
    res_no45 = solve_puzzle(KILLER_UNSOLVABLE, use_rule_of_45=False)
    assert res_r45.status is SolveStatus.UNSOLVABLE
    assert res_no45.status is SolveStatus.UNSOLVABLE
    assert res_r45.solution is None


# ---------------------------------------------------------------------------
# is_valid_solution tests
# ---------------------------------------------------------------------------


def test_is_valid_solution_accepts_valid_classic_and_killer_grids() -> None:
    """Verify is_valid_solution returns True on verified Classic and Killer solutions."""
    assert is_valid_solution(CLASSIC_EASY, CLASSIC_EASY_SOLUTION) is True
    assert is_valid_solution(CLASSIC_MEDIUM, CLASSIC_MEDIUM_SOLUTION) is True
    assert is_valid_solution(CLASSIC_HARD, CLASSIC_HARD_SOLUTION) is True
    assert is_valid_solution(CLASSIC_17_CLUE, CLASSIC_17_CLUE_SOLUTION) is True
    assert is_valid_solution(CLASSIC_INKALA, CLASSIC_INKALA_SOLUTION) is True
    assert is_valid_solution(KILLER_EASY_ZERO_GIVENS, KILLER_EASY_ZERO_GIVENS_SOLUTION) is True
    assert is_valid_solution(KILLER_HARD_ZERO_GIVENS, KILLER_HARD_ZERO_GIVENS_SOLUTION) is True
    assert is_valid_solution(KILLER_PARTIAL_GIVENS, KILLER_PARTIAL_GIVENS_SOLUTION) is True


def test_is_valid_solution_rejects_malformed_and_rule_violating_grids() -> None:
    """Verify is_valid_solution catches bad lengths, values, givens, houses, and cages."""
    # Wrong length.
    assert is_valid_solution(CLASSIC_EASY, CLASSIC_EASY_SOLUTION[:-1]) is False
    assert is_valid_solution(CLASSIC_EASY, (*CLASSIC_EASY_SOLUTION, 1)) is False

    # Incomplete cell (0), out-of-range digit, or boolean value.
    with_zero = list(CLASSIC_EASY_SOLUTION)
    with_zero[2] = 0
    assert is_valid_solution(CLASSIC_EASY, with_zero) is False

    with_ten = list(CLASSIC_EASY_SOLUTION)
    with_ten[2] = 10
    assert is_valid_solution(CLASSIC_EASY, with_ten) is False

    with_bool: list[int] = list(CLASSIC_EASY_SOLUTION)
    with_bool[2] = True
    assert is_valid_solution(CLASSIC_EASY, with_bool) is False

    # Valid completed Sudoku grid that violates CLASSIC_EASY givens.
    assert is_valid_solution(CLASSIC_EASY, CLASSIC_INKALA_SOLUTION) is False

    # Duplicate digit in a house (swap two digits on the same row to break columns/boxes).
    broken_house = list(CLASSIC_EASY_SOLUTION)
    broken_house[2], broken_house[3] = broken_house[3], broken_house[2]
    assert is_valid_solution(CLASSIC_EASY, broken_house) is False

    # Valid Classic grid that violates Killer cage sums.
    assert is_valid_solution(KILLER_EASY_ZERO_GIVENS, CLASSIC_INKALA_SOLUTION) is False

    # Valid Classic grid that violates Killer cross-box cage distinctness while matching sum.
    # In CLASSIC_EASY_SOLUTION: (2, 5)=2 and (3, 7)=2, while (2, 6)=5 and (3, 6)=4 -> sum=13.
    cross_box_repeat_cage = SudokuPuzzle(
        grid=(0,) * CELL_COUNT,
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(
                cells=(CellCoord(2, 5), CellCoord(2, 6), CellCoord(3, 6), CellCoord(3, 7)),
                target_sum=13,
            ),
        ),
        require_full_cage_coverage=False,
    )
    assert is_valid_solution(cross_box_repeat_cage, CLASSIC_EASY_SOLUTION) is False

    # Variant/cage mismatch on puzzle itself.
    classic_with_cages = SudokuPuzzle(
        grid=CLASSIC_EASY.grid,
        variant=PuzzleVariant.CLASSIC,
        cages=(KillerCage(cells=(CellCoord(0, 0),), target_sum=5),),
    )
    assert is_valid_solution(classic_with_cages, CLASSIC_EASY_SOLUTION) is False

    killer_no_cages = SudokuPuzzle(
        grid=(0,) * CELL_COUNT,
        variant=PuzzleVariant.KILLER,
        cages=(),
    )
    assert is_valid_solution(killer_no_cages, CLASSIC_EASY_SOLUTION) is False

    # Sanity check ALL_DIGITS_MASK consistency.
    assert ALL_DIGITS_MASK == 0b111111111
