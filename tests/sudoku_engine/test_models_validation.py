"""Unit tests for domain models, exceptions, validation, and canonical hashing."""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest

from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    PuzzleValidationError,
    SolverTimeoutError,
    SudokuEngineError,
    UnsolvablePuzzleError,
)
from sudoku_engine.models import (
    ALL_DIGITS_MASK,
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    FULL_BOARD_SUM,
    CandidateElimination,
    CellCoord,
    CellPlacement,
    DifficultyReport,
    DifficultyTier,
    KillerCage,
    PuzzleVariant,
    SolveResult,
    SolverTelemetry,
    SolveStatus,
    SolveStep,
    SudokuPuzzle,
    TechniqueName,
)
from sudoku_engine.validation import (
    MAX_CAGE_SUM,
    MIN_CAGE_SUM,
    are_cells_contiguous,
    assert_valid_puzzle,
    canonical_puzzle_hash,
    validate_puzzle,
)

VALID_CLASSIC_STRING = (
    "530070000600195000098000060800060003400803001700020006060000280000419005000080079"
)

VALID_SOLVED_STRING = (
    "534678912672195348198342567859761423426853791713924856961537284287419635345286179"
)
VALID_SOLVED_GRID: tuple[int, ...] = tuple(int(ch) for ch in VALID_SOLVED_STRING)


def _build_valid_full_killer_cages() -> tuple[KillerCage, ...]:
    """Build a valid 81-cell full-board Killer cage partition from VALID_SOLVED_GRID.

    Each row is split into three contiguous horizontal cages of sizes 2, 3, and 4
    so every cage has distinct digits, orthogonal contiguity, zero overlap, and
    the 27 cages partition all 81 cells with total sum 405.

    Returns:
        Tuple of 27 valid ``KillerCage`` instances covering all 81 cells.
    """
    cages: list[KillerCage] = []
    spans = ((0, 2), (2, 5), (5, 9))
    for row in range(BOARD_SIZE):
        for start_col, end_col in spans:
            cells = tuple(CellCoord(row, col) for col in range(start_col, end_col))
            target_sum = sum(VALID_SOLVED_GRID[cell.index] for cell in cells)
            cages.append(KillerCage(cells=cells, target_sum=target_sum))
    return tuple(cages)


def test_sudoku_engine_has_zero_django_imports() -> None:
    """Verify Wave 1 engine modules contain zero Django imports."""
    engine_dir = Path(__file__).resolve().parents[2] / "src" / "sudoku_engine"
    for filename in ("exceptions.py", "models.py", "validation.py", "combinations.py"):
        tree = ast.parse((engine_dir / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("django")
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert not node.module.startswith("django")


def test_exception_hierarchy_and_validation_error_attributes() -> None:
    """Verify domain exception inheritance and PuzzleValidationError.errors handling."""
    assert issubclass(PuzzleValidationError, SudokuEngineError)
    assert issubclass(UnsolvablePuzzleError, SudokuEngineError)
    assert issubclass(NonUniquePuzzleError, SudokuEngineError)
    assert issubclass(SolverTimeoutError, SudokuEngineError)

    single = PuzzleValidationError("Invalid grid length.")
    assert single.errors == ("Invalid grid length.",)
    assert str(single) == "Invalid grid length."

    multi = PuzzleValidationError(["Error A", "Error B"])
    assert multi.errors == ("Error A", "Error B")
    assert str(multi) == "Error A; Error B"

    empty = PuzzleValidationError(())
    assert empty.errors == ()
    assert str(empty) == "Puzzle failed validation."

    custom = PuzzleValidationError(["Detail"], message="Custom summary")
    assert custom.errors == ("Detail",)
    assert str(custom) == "Custom summary"


def test_constants_and_enums_match_public_contract() -> None:
    """Verify board constants and all StrEnum member names and values."""
    assert BOARD_SIZE == 9
    assert BOX_SIZE == 3
    assert CELL_COUNT == 81
    assert FULL_BOARD_SUM == 405
    assert ALL_DIGITS_MASK == 0b111111111

    assert PuzzleVariant.CLASSIC.value == "classic"
    assert str(PuzzleVariant.CLASSIC) == "classic"
    assert PuzzleVariant.KILLER.value == "killer"
    assert str(PuzzleVariant.KILLER) == "killer"

    assert [s.value for s in SolveStatus] == [
        "solved_unique",
        "solved_multiple",
        "unsolvable",
        "timeout",
    ]
    assert [t.value for t in DifficultyTier] == [
        "easy",
        "medium",
        "hard",
        "expert",
        "diabolical",
    ]

    expected_techniques = [
        "single_cell_cage",
        "naked_single",
        "cage_last_cell",
        "hidden_single",
        "unique_cage_combination",
        "rule_of_45",
        "cage_combination_pruning",
        "pointing_pair",
        "box_line_reduction",
        "naked_pair",
        "naked_triple",
        "hidden_pair",
        "hidden_triple",
        "cage_splitting",
        "naked_cage_subset",
        "x_wing",
        "fallback_search",
    ]
    assert [tech.value for tech in TechniqueName] == expected_techniques
    for tech in TechniqueName:
        assert tech.value == tech.name.lower()


def test_cell_coord_properties_ordering_and_validation() -> None:
    """Verify CellCoord index, box, 1-indexed label, ordering, and bounds checking."""
    origin = CellCoord(0, 0)
    assert origin.index == 0
    assert origin.box == 0
    assert origin.label == "R1C1"

    center = CellCoord(4, 4)
    assert center.index == 40
    assert center.box == 4
    assert center.label == "R5C5"

    corner = CellCoord(8, 8)
    assert corner.index == 80
    assert corner.box == 8
    assert corner.label == "R9C9"

    assert origin < CellCoord(0, 1) < CellCoord(1, 0) < corner
    assert CellCoord.from_index(40) == center
    assert CellCoord.from_index(0) == origin
    assert CellCoord.from_index(80) == corner

    attr_name = "row"
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(origin, attr_name, 1)

    for bad_row, bad_col in ((-1, 0), (9, 0), (0, -1), (0, 9), (True, 0), (0, False)):
        with pytest.raises(ValueError):
            CellCoord(bad_row, bad_col)

    for bad_index in (-1, 81, 100, True, False):
        with pytest.raises(ValueError):
            CellCoord.from_index(bad_index)


def test_killer_cage_methods_and_dict_serialization() -> None:
    """Verify KillerCage properties, normalization, and dict round-tripping."""
    cage = KillerCage(
        cells=(CellCoord(1, 2), CellCoord(0, 2), CellCoord(1, 1)),
        target_sum=14,
    )
    assert cage.size == 3
    assert cage.top_left == CellCoord(0, 2)

    normalized = cage.normalized()
    assert normalized.cells == (CellCoord(0, 2), CellCoord(1, 1), CellCoord(1, 2))
    assert normalized.target_sum == 14
    assert cage.cells[0] == CellCoord(1, 2)

    serialized = normalized.to_dict()
    assert serialized == {"cells": [[0, 2], [1, 1], [1, 2]], "target_sum": 14}
    assert KillerCage.from_dict(serialized) == normalized

    from_dict_variants = KillerCage.from_dict(
        {
            "cells": [{"row": 0, "col": 2}, [1, 1], CellCoord(1, 2)],
            "sum": 14,
        }
    )
    assert from_dict_variants == normalized

    from_both_keys = KillerCage.from_dict({"cells": [[0, 0]], "sum": 5, "target_sum": 5})
    assert from_both_keys == KillerCage(cells=(CellCoord(0, 0),), target_sum=5)

    empty_cage = KillerCage(cells=(), target_sum=5)
    assert empty_cage.size == 0
    with pytest.raises(ValueError, match="empty KillerCage"):
        _ = empty_cage.top_left


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"cells": [[0, 0]]},
        {"cells": [[0, 0]], "sum": 5, "target_sum": 6},
        {"cells": [[0, 0]], "sum": True, "target_sum": 1},
        {"cells": [[0, 0]], "sum": 1, "target_sum": True},
        {"cells": [[0, 0]], "sum": "5"},
        {"target_sum": 5},
        {"cells": "00", "target_sum": 5},
        {"cells": [[0]], "target_sum": 5},
        {"cells": [[0, 9]], "target_sum": 5},
        {"cells": [[True, 0]], "target_sum": 5},
        {"cells": [{"row": 9, "col": 0}], "target_sum": 5},
        {"cells": [{"row": "0", "col": 0}], "target_sum": 5},
        {"cells": [123], "target_sum": 5},
    ],
)
def test_killer_cage_from_dict_rejects_malformed_inputs(
    bad_payload: dict[str, object],
) -> None:
    """Verify malformed KillerCage payloads raise PuzzleValidationError."""
    with pytest.raises(PuzzleValidationError):
        KillerCage.from_dict(bad_payload)


def test_killer_cage_from_dict_rejects_non_mapping() -> None:
    """Verify non-mapping input to KillerCage.from_dict raises PuzzleValidationError."""
    from_dict_fn: Callable[..., KillerCage] = KillerCage.from_dict
    with pytest.raises(PuzzleValidationError):
        from_dict_fn(["not", "a", "mapping"])


def test_sudoku_puzzle_from_string_and_round_trip() -> None:
    """Verify SudokuPuzzle string parsing with zeros, dots, whitespace, and value_at."""
    dotted = VALID_CLASSIC_STRING.replace("0", ".")
    multiline = "\n".join(dotted[i : i + 9] for i in range(0, 81, 9))

    puzzle_zero = SudokuPuzzle.from_string(VALID_CLASSIC_STRING)
    puzzle_dot = SudokuPuzzle.from_string(f"  {multiline}  ")

    assert puzzle_zero == puzzle_dot
    assert puzzle_zero.variant is PuzzleVariant.CLASSIC
    assert puzzle_zero.to_string() == VALID_CLASSIC_STRING
    assert puzzle_zero.value_at(CellCoord(0, 0)) == 5
    assert puzzle_zero.value_at(CellCoord(0, 2)) == 0
    assert puzzle_zero.value_at(CellCoord(8, 8)) == 9

    with pytest.raises(PuzzleValidationError) as exc_short:
        SudokuPuzzle.from_string("12345")
    assert len(exc_short.value.errors) == 1

    with pytest.raises(PuzzleValidationError) as exc_chars:
        SudokuPuzzle.from_string("X" + VALID_CLASSIC_STRING[1:])
    assert "X" in exc_chars.value.errors[0]

    from_string_fn: Callable[..., SudokuPuzzle] = SudokuPuzzle.from_string
    with pytest.raises(PuzzleValidationError):
        from_string_fn(12345)


def test_sudoku_puzzle_from_dict_and_to_dict_all_grid_shapes() -> None:
    """Verify SudokuPuzzle.from_dict handles strings, flat lists, 9x9 lists, and Killer."""
    from_str = SudokuPuzzle.from_dict({"grid": VALID_CLASSIC_STRING})
    flat_ints = [int(ch) for ch in VALID_CLASSIC_STRING]
    nested_ints = [flat_ints[i : i + 9] for i in range(0, 81, 9)]

    from_flat = SudokuPuzzle.from_dict({"grid": flat_ints, "variant": "classic"})
    from_nested = SudokuPuzzle.from_dict({"grid": nested_ints, "variant": PuzzleVariant.CLASSIC})

    assert from_str == from_flat == from_nested
    assert SudokuPuzzle.from_dict(from_str.to_dict()) == from_str

    cages = _build_valid_full_killer_cages()
    killer_from_dict = SudokuPuzzle.from_dict(
        {
            "variant": "killer",
            "cages": [cage.to_dict() for cage in cages],
        }
    )
    assert killer_from_dict.variant is PuzzleVariant.KILLER
    assert killer_from_dict.grid == (0,) * CELL_COUNT
    assert killer_from_dict.cages == cages
    assert killer_from_dict.require_full_cage_coverage is True
    assert SudokuPuzzle.from_dict(killer_from_dict.to_dict()) == killer_from_dict

    partial_killer = SudokuPuzzle.from_dict(
        {
            "variant": "killer",
            "cages": [KillerCage(cells=(CellCoord(0, 0),), target_sum=5)],
            "require_full_cage_coverage": False,
        }
    )
    assert partial_killer.require_full_cage_coverage is False
    assert SudokuPuzzle.from_dict(partial_killer.to_dict()) == partial_killer


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"variant": "hyper"},
        {"variant": 42},
        {"grid": 123},
        {"grid": [0] * 80},
        {"grid": [0] * 80 + [10]},
        {"grid": [0] * 80 + [True]},
        {"grid": [[0] * 9 for _ in range(8)] + [[0] * 8]},
        {"grid": [[0] * 9 for _ in range(8)] + [[0] * 8 + [11]]},
        {"grid": [[0] * 9 for _ in range(8)] + [[0] * 8 + [False]]},
        {"variant": "killer", "cages": "not-a-list"},
        {"variant": "killer", "cages": [42]},
        {"variant": "killer", "cages": [], "require_full_cage_coverage": "yes"},
    ],
)
def test_sudoku_puzzle_from_dict_rejects_malformed_payloads(
    bad_payload: dict[str, object],
) -> None:
    """Verify malformed SudokuPuzzle dictionary payloads raise PuzzleValidationError."""
    with pytest.raises(PuzzleValidationError):
        SudokuPuzzle.from_dict(bad_payload)


def test_sudoku_puzzle_from_dict_rejects_non_mapping() -> None:
    """Verify non-mapping input to SudokuPuzzle.from_dict raises PuzzleValidationError."""
    from_dict_fn: Callable[..., SudokuPuzzle] = SudokuPuzzle.from_dict
    with pytest.raises(PuzzleValidationError):
        from_dict_fn(["invalid"])


def test_solver_result_step_and_difficulty_report_models() -> None:
    """Verify SolveResult, SolveStep, placements, eliminations, and DifficultyReport."""
    telemetry = SolverTelemetry(
        elapsed_ms=4.25,
        nodes_explored=12,
        backtracks=3,
        propagation_steps=48,
    )

    unique = SolveResult(
        status=SolveStatus.SOLVED_UNIQUE,
        solutions=(VALID_SOLVED_GRID,),
        telemetry=telemetry,
    )
    assert unique.solution == VALID_SOLVED_GRID
    assert unique.is_unique is True
    assert unique.solution_count == 1

    multiple = SolveResult(
        status=SolveStatus.SOLVED_MULTIPLE,
        solutions=(VALID_SOLVED_GRID, VALID_SOLVED_GRID),
        telemetry=telemetry,
    )
    assert multiple.solution == VALID_SOLVED_GRID
    assert multiple.is_unique is False
    assert multiple.solution_count == 2

    unsolvable = SolveResult(
        status=SolveStatus.UNSOLVABLE,
        solutions=(),
        telemetry=telemetry,
    )
    assert unsolvable.solution is None
    assert unsolvable.is_unique is False
    assert unsolvable.solution_count == 0

    timed_out_partial = SolveResult(
        status=SolveStatus.TIMEOUT,
        solutions=(VALID_SOLVED_GRID,),
        telemetry=telemetry,
    )
    assert timed_out_partial.solution == VALID_SOLVED_GRID
    assert timed_out_partial.is_unique is False
    assert timed_out_partial.solution_count == 1

    placement = CellPlacement(coord=CellCoord(0, 0), digit=5)
    elimination = CandidateElimination(coord=CellCoord(0, 1), digits=(1, 2))
    step = SolveStep(
        technique=TechniqueName.UNIQUE_CAGE_COMBINATION,
        difficulty_weight=25,
        placements=(placement,),
        eliminations=(elimination,),
        highlight_cells=(CellCoord(0, 0), CellCoord(0, 1)),
        highlight_cages=(0,),
        explanation="2-cell cage with sum 3 must contain {1, 2}.",
    )
    assert step.technique is TechniqueName.UNIQUE_CAGE_COMBINATION
    assert step.placements == (placement,)
    assert step.eliminations == (elimination,)

    report = DifficultyReport(
        tier=DifficultyTier.HARD,
        score=420,
        technique_counts={TechniqueName.NAKED_SINGLE: 14, TechniqueName.X_WING: 1},
        required_backtracking=False,
        elapsed_ms=11.5,
    )
    assert report.tier is DifficultyTier.HARD
    assert report.score == 420

    for bad_digit in (0, 10, -1, True):
        with pytest.raises(ValueError):
            CellPlacement(coord=CellCoord(0, 0), digit=bad_digit)
        with pytest.raises(ValueError):
            CandidateElimination(coord=CellCoord(0, 0), digits=(bad_digit,))


def test_min_and_max_cage_sum_tables() -> None:
    """Verify exact mathematical minimum and maximum cage sums for sizes 1..9."""
    assert MIN_CAGE_SUM == {1: 1, 2: 3, 3: 6, 4: 10, 5: 15, 6: 21, 7: 28, 8: 36, 9: 45}
    assert MAX_CAGE_SUM == {1: 9, 2: 17, 3: 24, 4: 30, 5: 35, 6: 39, 7: 42, 8: 44, 9: 45}


def test_are_cells_contiguous_shapes() -> None:
    """Verify orthogonal 4-neighbor BFS contiguity across valid and invalid shapes."""
    assert are_cells_contiguous(()) is False
    assert are_cells_contiguous((CellCoord(4, 4),)) is True
    assert are_cells_contiguous((CellCoord(0, 0), CellCoord(0, 1), CellCoord(1, 1))) is True
    assert (
        are_cells_contiguous((CellCoord(2, 2), CellCoord(2, 3), CellCoord(3, 2), CellCoord(3, 3)))
        is True
    )
    assert are_cells_contiguous((CellCoord(0, 0), CellCoord(1, 1))) is False
    assert (
        are_cells_contiguous((CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 3), CellCoord(0, 4)))
        is False
    )


def test_validate_classic_puzzles_valid_and_invalid_cases() -> None:
    """Verify Classic Sudoku validation accepts valid grids and rejects defects."""
    valid_puzzle = SudokuPuzzle.from_string(VALID_CLASSIC_STRING)
    assert validate_puzzle(valid_puzzle) == ()
    assert_valid_puzzle(valid_puzzle)
    assert_valid_puzzle(SudokuPuzzle())

    short_grid = SudokuPuzzle(grid=(0,) * 80)
    assert any("81" in err for err in validate_puzzle(short_grid))

    bool_grid = SudokuPuzzle(grid=(True,) + (0,) * 80)
    assert any("integer" in err for err in validate_puzzle(bool_grid))

    out_of_range_grid = SudokuPuzzle(grid=(10,) + (0,) * 80)
    assert any("0..9" in err for err in validate_puzzle(out_of_range_grid))

    row_dup = list((0,) * CELL_COUNT)
    row_dup[0] = 5
    row_dup[8] = 5
    row_errors = validate_puzzle(SudokuPuzzle(grid=tuple(row_dup)))
    assert any("row 1" in err for err in row_errors)

    col_dup = list((0,) * CELL_COUNT)
    col_dup[0] = 7
    col_dup[72] = 7
    col_errors = validate_puzzle(SudokuPuzzle(grid=tuple(col_dup)))
    assert any("column 1" in err for err in col_errors)

    box_dup = list((0,) * CELL_COUNT)
    box_dup[0] = 9
    box_dup[10] = 9
    box_errors = validate_puzzle(SudokuPuzzle(grid=tuple(box_dup)))
    assert any("box 1" in err for err in box_errors)

    classic_with_cages = SudokuPuzzle(
        grid=valid_puzzle.grid,
        variant=PuzzleVariant.CLASSIC,
        cages=(KillerCage(cells=(CellCoord(0, 0),), target_sum=5),),
    )
    with pytest.raises(PuzzleValidationError) as exc_info:
        assert_valid_puzzle(classic_with_cages)
    assert any("must not define Killer cages" in err for err in exc_info.value.errors)


def test_validate_killer_puzzles_valid_full_partial_and_givens() -> None:
    """Verify full-coverage, partial-coverage, and partial-given Killer puzzles pass."""
    cages = _build_valid_full_killer_cages()

    zero_given_killer = SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=cages)
    assert validate_puzzle(zero_given_killer) == ()
    assert_valid_puzzle(zero_given_killer)

    partial_givens = [0] * CELL_COUNT
    partial_givens[CellCoord(0, 0).index] = VALID_SOLVED_GRID[CellCoord(0, 0).index]
    partial_givens[CellCoord(0, 2).index] = VALID_SOLVED_GRID[CellCoord(0, 2).index]
    partial_givens[CellCoord(0, 3).index] = VALID_SOLVED_GRID[CellCoord(0, 3).index]
    hybrid_killer = SudokuPuzzle(
        grid=tuple(partial_givens),
        variant=PuzzleVariant.KILLER,
        cages=cages,
    )
    assert validate_puzzle(hybrid_killer) == ()

    partial_cage_killer = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=cages[:2],
        require_full_cage_coverage=False,
    )
    assert validate_puzzle(partial_cage_killer) == ()


def test_validate_killer_structural_and_sum_errors() -> None:
    """Verify Killer validation catches empty cages, size/sum/contiguity/overlap/405."""
    no_cages = SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=())
    assert any("at least one cage" in err for err in validate_puzzle(no_cages))

    empty_cage = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(), target_sum=5),),
        require_full_cage_coverage=False,
    )
    assert any("between 1 and 9 cells" in err for err in validate_puzzle(empty_cage))

    oversized_cells = tuple(CellCoord(0, col) for col in range(9)) + (CellCoord(1, 8),)
    oversized = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=oversized_cells, target_sum=45),),
        require_full_cage_coverage=False,
    )
    assert any("between 1 and 9 cells" in err for err in validate_puzzle(oversized))

    duplicate_cell_cage = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 0)), target_sum=5),),
        require_full_cage_coverage=False,
    )
    assert any("duplicate cell" in err for err in validate_puzzle(duplicate_cell_cage))

    disconnected = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(1, 1)), target_sum=10),),
        require_full_cage_coverage=False,
    )
    assert any("not orthogonally contiguous" in err for err in validate_puzzle(disconnected))

    for bad_sum in (2, 18):
        impossible_sum = SudokuPuzzle(
            variant=PuzzleVariant.KILLER,
            cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=bad_sum),),
            require_full_cage_coverage=False,
        )
        assert any("out of valid range" in err for err in validate_puzzle(impossible_sum))

    bool_sum = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0),), target_sum=True),),
        require_full_cage_coverage=False,
    )
    assert any("target_sum must be an integer" in err for err in validate_puzzle(bool_sum))

    overlapping = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=10),
            KillerCage(cells=(CellCoord(0, 1), CellCoord(0, 2)), target_sum=11),
        ),
        require_full_cage_coverage=False,
    )
    assert any("overlaps" in err for err in validate_puzzle(overlapping))

    full_cages = list(_build_valid_full_killer_cages())
    uncovered = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=tuple(full_cages[:-1]),
        require_full_cage_coverage=True,
    )
    uncovered_errors = validate_puzzle(uncovered)
    assert any("uncovered" in err for err in uncovered_errors)
    assert any("expected 405" in err for err in uncovered_errors)

    wrong_total_cages = list(full_cages)
    first_cage = wrong_total_cages[0]
    wrong_total_cages[0] = KillerCage(cells=first_cage.cells, target_sum=first_cage.target_sum + 1)
    wrong_total = SudokuPuzzle(
        variant=PuzzleVariant.KILLER,
        cages=tuple(wrong_total_cages),
        require_full_cage_coverage=True,
    )
    assert any("expected 405" in err for err in validate_puzzle(wrong_total))


def test_validate_killer_prefilled_given_conflicts() -> None:
    """Verify Killer validation catches duplicate, overflowing, and infeasible givens."""
    # Cross-house L-shaped cage: R1C3 (box 0) and R2C4 (box 1) share no row/col/box.
    cross_house_cage = KillerCage(
        cells=(CellCoord(0, 2), CellCoord(0, 3), CellCoord(1, 3)),
        target_sum=15,
    )
    dup_given_grid = [0] * CELL_COUNT
    dup_given_grid[CellCoord(0, 2).index] = 4
    dup_given_grid[CellCoord(1, 3).index] = 4
    dup_given_puzzle = SudokuPuzzle(
        grid=tuple(dup_given_grid),
        variant=PuzzleVariant.KILLER,
        cages=(cross_house_cage,),
        require_full_cage_coverage=False,
    )
    assert any("duplicate given digit 4" in err for err in validate_puzzle(dup_given_puzzle))

    # Givens exceed cage sum.
    exceed_grid = [0] * CELL_COUNT
    exceed_grid[CellCoord(0, 0).index] = 8
    exceed_puzzle = SudokuPuzzle(
        grid=tuple(exceed_grid),
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=7),),
        require_full_cage_coverage=False,
    )
    assert any("exceeding target sum" in err for err in validate_puzzle(exceed_puzzle))

    # Fully filled cage with sum mismatch (under target).
    under_full_grid = [0] * CELL_COUNT
    under_full_grid[CellCoord(0, 0).index] = 2
    under_full_grid[CellCoord(0, 1).index] = 3
    under_full_puzzle = SudokuPuzzle(
        grid=tuple(under_full_grid),
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=10),),
        require_full_cage_coverage=False,
    )
    assert any("fully filled with sum 5" in err for err in validate_puzzle(under_full_puzzle))

    # Partially filled 2-cell cage sum 10 with given 5 (would force duplicate 5).
    infeasible_pair_grid = [0] * CELL_COUNT
    infeasible_pair_grid[CellCoord(0, 0).index] = 5
    infeasible_pair = SudokuPuzzle(
        grid=tuple(infeasible_pair_grid),
        variant=PuzzleVariant.KILLER,
        cages=(KillerCage(cells=(CellCoord(0, 0), CellCoord(0, 1)), target_sum=10),),
        require_full_cage_coverage=False,
    )
    assert any("no valid combination" in err for err in validate_puzzle(infeasible_pair))

    # Partially filled 3-cell cage sum 20 with given 1 (max remaining is 8 + 9 = 17).
    infeasible_triple_grid = [0] * CELL_COUNT
    infeasible_triple_grid[CellCoord(0, 0).index] = 1
    infeasible_triple = SudokuPuzzle(
        grid=tuple(infeasible_triple_grid),
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(
                cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)),
                target_sum=20,
            ),
        ),
        require_full_cage_coverage=False,
    )
    assert any("no valid combination" in err for err in validate_puzzle(infeasible_triple))

    # Partially filled 3-cell cage sum 10 with givens 1 and 9 (leaves 0 for third cell).
    zero_residual_grid = [0] * CELL_COUNT
    zero_residual_grid[CellCoord(0, 0).index] = 1
    zero_residual_grid[CellCoord(0, 1).index] = 9
    zero_residual = SudokuPuzzle(
        grid=tuple(zero_residual_grid),
        variant=PuzzleVariant.KILLER,
        cages=(
            KillerCage(
                cells=(CellCoord(0, 0), CellCoord(0, 1), CellCoord(0, 2)),
                target_sum=10,
            ),
        ),
        require_full_cage_coverage=False,
    )
    assert any("no valid combination" in err for err in validate_puzzle(zero_residual))


def test_canonical_puzzle_hash_is_order_independent_and_sensitive_to_changes() -> None:
    """Verify SHA-256 fingerprint ignores cage/cell ordering and detects mutations."""
    cages = _build_valid_full_killer_cages()
    puzzle_a = SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=cages)

    # Reverse cage order and reverse cell order inside every cage.
    reordered_cages = tuple(
        KillerCage(cells=tuple(reversed(cage.cells)), target_sum=cage.target_sum)
        for cage in reversed(cages)
    )
    puzzle_b = SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=reordered_cages)

    hash_a = canonical_puzzle_hash(puzzle_a)
    hash_b = puzzle_b.canonical_hash()
    assert len(hash_a) == 64
    assert all(ch in "0123456789abcdef" for ch in hash_a)
    assert hash_a == hash_b

    # Mutating a cage target sum changes the digest.
    mutated_cages = list(cages)
    mutated_cages[0] = KillerCage(cells=cages[0].cells, target_sum=cages[0].target_sum + 1)
    assert (
        canonical_puzzle_hash(
            SudokuPuzzle(variant=PuzzleVariant.KILLER, cages=tuple(mutated_cages))
        )
        != hash_a
    )

    # Mutating a single grid given changes the digest.
    classic_a = SudokuPuzzle.from_string(VALID_CLASSIC_STRING)
    classic_b = SudokuPuzzle.from_string(VALID_CLASSIC_STRING.replace("0", "."))
    assert classic_a.canonical_hash() == classic_b.canonical_hash()

    mutated_grid = list(classic_a.grid)
    mutated_grid[2] = 4
    classic_mutated = SudokuPuzzle(grid=tuple(mutated_grid), variant=PuzzleVariant.CLASSIC)
    assert classic_mutated.canonical_hash() != classic_a.canonical_hash()

    # Different variants with identical empty grid and no cages produce different digests.
    empty_classic = SudokuPuzzle(variant=PuzzleVariant.CLASSIC)
    empty_killer = SudokuPuzzle(variant=PuzzleVariant.KILLER)
    assert empty_classic.canonical_hash() != empty_killer.canonical_hash()
