"""Curated, solver-verified Classic and Killer Sudoku test fixtures.

Every uniquely solvable fixture in this module is paired with its verified
81-integer ground-truth solution grid. Multi-solution and unsolvable fixtures
are structurally valid puzzles (passing ``validate_puzzle``) designed to
exercise solution counting, ambiguity detection, and contradiction handling.
"""

from __future__ import annotations

from collections.abc import Sequence

from sudoku_engine.models import (
    CELL_COUNT,
    CellCoord,
    KillerCage,
    PuzzleVariant,
    SudokuPuzzle,
)

__all__ = [
    "CLASSIC_17_CLUE",
    "CLASSIC_17_CLUE_SOLUTION",
    "CLASSIC_EASY",
    "CLASSIC_EASY_SOLUTION",
    "CLASSIC_HARD",
    "CLASSIC_HARD_SOLUTION",
    "CLASSIC_INKALA",
    "CLASSIC_INKALA_SOLUTION",
    "CLASSIC_MEDIUM",
    "CLASSIC_MEDIUM_SOLUTION",
    "CLASSIC_MULTI_SOLUTION",
    "CLASSIC_UNSOLVABLE",
    "KILLER_EASY_ZERO_GIVENS",
    "KILLER_EASY_ZERO_GIVENS_SOLUTION",
    "KILLER_HARD_ZERO_GIVENS",
    "KILLER_HARD_ZERO_GIVENS_SOLUTION",
    "KILLER_MULTI_SOLUTION",
    "KILLER_PARTIAL_GIVENS",
    "KILLER_PARTIAL_GIVENS_SOLUTION",
    "KILLER_UNSOLVABLE",
    "UNIQUE_CLASSIC_FIXTURES",
    "UNIQUE_KILLER_FIXTURES",
    "build_killer_puzzle",
    "parse_solution_grid",
]

CageSpec = tuple[tuple[tuple[int, int], ...], int]


def parse_solution_grid(raw: str) -> tuple[int, ...]:
    """Parse an 81-character solved grid string into a tuple of integers ``1..9``.

    Args:
        raw: 81-character string of digits ``'1'..'9'`` (whitespace ignored).

    Returns:
        81-element tuple of integers in ``1..9``.
    """
    cleaned = "".join(raw.split())
    return tuple(int(ch) for ch in cleaned)


def build_killer_puzzle(
    cage_specs: Sequence[CageSpec],
    *,
    grid_str: str | None = None,
    require_full_cage_coverage: bool = True,
) -> SudokuPuzzle:
    """Construct a Killer ``SudokuPuzzle`` from compact ``(coords, sum)`` specs.

    Args:
        cage_specs: Sequence of ``(cells, target_sum)`` entries where each cell
            is a ``(row, col)`` pair in ``0..8``.
        grid_str: Optional 81-character given-clues string; defaults to all zeros.
        require_full_cage_coverage: Whether cages must partition all 81 cells.

    Returns:
        Immutable Killer :class:`SudokuPuzzle`.
    """
    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row=row, col=col) for row, col in coords),
            target_sum=target_sum,
        )
        for coords, target_sum in cage_specs
    )
    if grid_str is None:
        grid: tuple[int, ...] = (0,) * CELL_COUNT
    else:
        grid = tuple(0 if ch == "." else int(ch) for ch in "".join(grid_str.split()))
    return SudokuPuzzle(
        grid=grid,
        variant=PuzzleVariant.KILLER,
        cages=cages,
        require_full_cage_coverage=require_full_cage_coverage,
    )


# ---------------------------------------------------------------------------
# Classic Sudoku fixtures
# ---------------------------------------------------------------------------

CLASSIC_EASY: SudokuPuzzle = SudokuPuzzle.from_string(
    "530070000600195000098000060800060003400803001700020006060000280000419005000080079"
)
CLASSIC_EASY_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "534678912672195348198342567859761423426853791713924856961537284287419635345286179"
)

CLASSIC_MEDIUM: SudokuPuzzle = SudokuPuzzle.from_string(
    "300200000000107000706030500070009080900020004010800050009040301000702000000008006"
)
CLASSIC_MEDIUM_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "351286497492157638786934512275469183938521764614873259829645371163792845547318926"
)

# Arto Inkala's "AI Escargot" (23 clues, requires advanced deductions / search).
CLASSIC_HARD: SudokuPuzzle = SudokuPuzzle.from_string(
    "100007090030020008009600500005300900010080002600004000300000010040000007007000300"
)
CLASSIC_HARD_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "162857493534129678789643521475312986913586742628794135356478219241935867897261354"
)

# Verified minimal 17-clue Classic Sudoku.
CLASSIC_17_CLUE: SudokuPuzzle = SudokuPuzzle.from_string(
    "000000010400000000020000000000050407008000300001090000300400200050100000000806000"
)
CLASSIC_17_CLUE_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "693784512487512936125963874932651487568247391741398625319475268856129743274836159"
)

# Arto Inkala's notorious 2012 "World's Hardest Sudoku" (21 clues).
CLASSIC_INKALA: SudokuPuzzle = SudokuPuzzle.from_string(
    "800000000003600000070090200050007000000045700000100030001000068008500010090000400"
)
CLASSIC_INKALA_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "812753649943682175675491283154237896369845721287169534521974368438526917796318452"
)

# Under-constrained Classic puzzle with >= 6 distinct valid solutions.
CLASSIC_MULTI_SOLUTION: SudokuPuzzle = SudokuPuzzle.from_string(
    "530070000600195000098000060800060003400803001700020006060000000000419000000080000"
)

# Structurally valid Classic puzzle (zero duplicate givens) with zero solutions:
# R1C3 is set to 1 (non-conflicting with row/col/box givens), contradicting the
# unique solution of CLASSIC_EASY where R1C3 must be 4.
CLASSIC_UNSOLVABLE: SudokuPuzzle = SudokuPuzzle.from_string(
    "531070000600195000098000060800060003400803001700020006060000280000419005000080079"
)

# ---------------------------------------------------------------------------
# Killer Sudoku fixtures
# ---------------------------------------------------------------------------

# Verified unique 0-given full 81-cell Killer Sudoku (36 contiguous cages, sum 405).
_KILLER_EASY_CAGE_SPECS: tuple[CageSpec, ...] = (
    (((0, 0), (1, 0)), 11),
    (((0, 1), (0, 2)), 7),
    (((0, 3), (1, 3), (2, 3)), 10),
    (((0, 4), (1, 4)), 16),
    (((0, 5), (0, 6)), 17),
    (((0, 7), (0, 8)), 3),
    (((1, 1), (2, 0), (2, 1)), 17),
    (((1, 2), (2, 2)), 10),
    (((1, 5), (1, 6), (2, 5)), 10),
    (((1, 7), (1, 8), (2, 8)), 19),
    (((2, 4), (3, 4), (3, 5)), 11),
    (((2, 6), (2, 7)), 11),
    (((3, 0), (3, 1)), 13),
    (((3, 2), (4, 2)), 15),
    (((3, 3), (4, 3)), 15),
    (((3, 6), (3, 7), (4, 7)), 15),
    (((3, 8),), 3),
    (((4, 0),), 4),
    (((4, 1), (5, 1)), 3),
    (((4, 4), (4, 5)), 8),
    (((4, 6), (5, 5), (5, 6)), 19),
    (((4, 8), (5, 8)), 7),
    (((5, 0), (6, 0), (7, 0)), 18),
    (((5, 2), (5, 3), (6, 3)), 17),
    (((5, 4), (6, 4)), 5),
    (((5, 7), (6, 7)), 13),
    (((6, 1), (6, 2)), 7),
    (((6, 5), (7, 5)), 16),
    (((6, 6), (7, 6)), 8),
    (((6, 8), (7, 8), (8, 8)), 18),
    (((7, 1), (7, 2)), 15),
    (((7, 3), (7, 4)), 5),
    (((7, 7), (8, 6), (8, 7)), 11),
    (((8, 0), (8, 1)), 7),
    (((8, 2), (8, 3)), 7),
    (((8, 4), (8, 5)), 14),
)

KILLER_EASY_ZERO_GIVENS: SudokuPuzzle = build_killer_puzzle(_KILLER_EASY_CAGE_SPECS)
KILLER_EASY_ZERO_GIVENS_SOLUTION: tuple[int, ...] = CLASSIC_EASY_SOLUTION

# Verified unique 0-given full 81-cell Killer Sudoku with ZERO single-cell cages
# (28 contiguous cages of sizes 2..4, sum 405). Enabling Rule-of-45 virtual cages
# cuts search nodes by >20x compared to use_rule_of_45=False.
_KILLER_HARD_CAGE_SPECS: tuple[CageSpec, ...] = (
    (((0, 0), (0, 1)), 9),
    (((0, 2), (0, 3)), 9),
    (((0, 4), (0, 5), (1, 4), (1, 5)), 18),
    (((0, 6), (1, 6), (1, 7), (2, 6)), 16),
    (((0, 7), (0, 8), (1, 8)), 18),
    (((1, 0), (2, 0), (2, 1)), 22),
    (((1, 1), (1, 2)), 7),
    (((1, 3), (2, 2), (2, 3)), 15),
    (((2, 4), (2, 5), (3, 5)), 17),
    (((2, 7), (2, 8)), 11),
    (((3, 0), (4, 0), (5, 0), (5, 1)), 14),
    (((3, 1), (3, 2)), 9),
    (((3, 3), (3, 4), (4, 4)), 9),
    (((3, 6), (3, 7), (4, 7)), 19),
    (((3, 8), (4, 8), (5, 8)), 11),
    (((4, 1), (4, 2)), 15),
    (((4, 3), (5, 2), (5, 3)), 16),
    (((4, 5), (4, 6), (5, 5)), 21),
    (((5, 4), (6, 3), (6, 4), (7, 4)), 24),
    (((5, 6), (5, 7)), 8),
    (((6, 0), (6, 1), (6, 2)), 8),
    (((6, 5), (7, 5), (7, 6)), 19),
    (((6, 6), (6, 7), (6, 8)), 17),
    (((7, 0), (8, 0), (8, 1)), 20),
    (((7, 1), (7, 2)), 11),
    (((7, 3), (8, 2), (8, 3), (8, 4)), 15),
    (((7, 7), (7, 8), (8, 7), (8, 8)), 15),
    (((8, 5), (8, 6)), 12),
)

KILLER_HARD_ZERO_GIVENS: SudokuPuzzle = build_killer_puzzle(_KILLER_HARD_CAGE_SPECS)
KILLER_HARD_ZERO_GIVENS_SOLUTION: tuple[int, ...] = CLASSIC_INKALA_SOLUTION

# Valid 0-given 20-cage Killer puzzle (sum 405) with >= 5 distinct solutions.
_KILLER_MULTI_CAGE_SPECS: tuple[CageSpec, ...] = (
    (((0, 0), (0, 1), (1, 0), (1, 1), (2, 0)), 22),
    (((0, 2), (0, 3), (1, 2), (1, 3), (1, 4)), 22),
    (((0, 4), (0, 5), (1, 5), (2, 4), (2, 5)), 26),
    (((0, 6), (0, 7), (0, 8), (1, 6), (1, 8)), 23),
    (((1, 7), (2, 6), (2, 7), (2, 8), (3, 7)), 24),
    (((2, 1), (2, 2), (3, 1)), 22),
    (((2, 3), (3, 2), (3, 3), (3, 4)), 25),
    (((3, 0), (4, 0), (4, 1)), 14),
    (((3, 5), (4, 4), (4, 5), (5, 4)), 11),
    (((3, 6), (4, 6), (5, 6)), 19),
    (((3, 8), (4, 7), (4, 8), (5, 7), (5, 8)), 24),
    (((4, 2), (4, 3), (5, 3)), 23),
    (((5, 0), (5, 1), (5, 2), (6, 0), (7, 0)), 22),
    (((5, 5), (6, 5), (7, 5), (8, 5), (8, 6)), 27),
    (((6, 1), (6, 2), (7, 1), (7, 2)), 22),
    (((6, 3), (7, 3), (8, 3)), 11),
    (((6, 4), (7, 4), (8, 4)), 12),
    (((6, 6), (6, 7), (7, 6), (7, 7)), 19),
    (((6, 8), (7, 8), (8, 7), (8, 8)), 25),
    (((8, 0), (8, 1), (8, 2)), 12),
)

KILLER_MULTI_SOLUTION: SudokuPuzzle = build_killer_puzzle(_KILLER_MULTI_CAGE_SPECS)

# Same 20-cage partition made uniquely solvable by 5 strategic given digits.
KILLER_PARTIAL_GIVENS: SudokuPuzzle = build_killer_puzzle(
    _KILLER_MULTI_CAGE_SPECS,
    grid_str=("500000900000000000000000000000001000000000000000000000900500000000000000000000000"),
)
KILLER_PARTIAL_GIVENS_SOLUTION: tuple[int, ...] = CLASSIC_EASY_SOLUTION

# Structurally valid 0-given Killer puzzle (contiguous cages, valid per-cage sums,
# total sum 405) whose arithmetic cage constraints admit zero valid solutions.
_KILLER_UNSOLVABLE_CAGE_SPECS: tuple[CageSpec, ...] = (
    (((0, 0), (1, 0)), 12),
    (((0, 1), (0, 2)), 6),
    *_KILLER_EASY_CAGE_SPECS[2:],
)

KILLER_UNSOLVABLE: SudokuPuzzle = build_killer_puzzle(_KILLER_UNSOLVABLE_CAGE_SPECS)

UNIQUE_CLASSIC_FIXTURES: tuple[tuple[str, SudokuPuzzle, tuple[int, ...]], ...] = (
    ("classic_easy", CLASSIC_EASY, CLASSIC_EASY_SOLUTION),
    ("classic_medium", CLASSIC_MEDIUM, CLASSIC_MEDIUM_SOLUTION),
    ("classic_hard", CLASSIC_HARD, CLASSIC_HARD_SOLUTION),
    ("classic_17_clue", CLASSIC_17_CLUE, CLASSIC_17_CLUE_SOLUTION),
    ("classic_inkala", CLASSIC_INKALA, CLASSIC_INKALA_SOLUTION),
)

UNIQUE_KILLER_FIXTURES: tuple[tuple[str, SudokuPuzzle, tuple[int, ...]], ...] = (
    ("killer_easy_zero_givens", KILLER_EASY_ZERO_GIVENS, KILLER_EASY_ZERO_GIVENS_SOLUTION),
    ("killer_hard_zero_givens", KILLER_HARD_ZERO_GIVENS, KILLER_HARD_ZERO_GIVENS_SOLUTION),
    ("killer_partial_givens", KILLER_PARTIAL_GIVENS, KILLER_PARTIAL_GIVENS_SOLUTION),
)
