"""Curated, solver-verified Classic and Killer Sudoku sample presets.

These presets power the interactive solver workspace preset selector so users can
load verified Classic and Killer Sudoku puzzles in one click without querying
the database.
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
    "SAMPLE_PRESETS",
    "get_sample_presets",
]

_CageSpec = tuple[tuple[tuple[int, int], ...], int]


def _build_killer_preset_puzzle(cage_specs: Sequence[_CageSpec]) -> SudokuPuzzle:
    """Construct an immutable zero-given Killer ``SudokuPuzzle`` from cage specs.

    Args:
        cage_specs: Sequence of ``(cells, target_sum)`` entries where each cell
            is a zero-indexed ``(row, col)`` pair in ``0..8``.

    Returns:
        Immutable Killer :class:`SudokuPuzzle` with full 81-cell cage coverage.
    """
    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row=row, col=col) for row, col in coords),
            target_sum=target_sum,
        )
        for coords, target_sum in cage_specs
    )
    return SudokuPuzzle(
        grid=(0,) * CELL_COUNT,
        variant=PuzzleVariant.KILLER,
        cages=cages,
        require_full_cage_coverage=True,
    )


def _serialize_preset(
    *,
    preset_id: str,
    name: str,
    difficulty: str,
    puzzle: SudokuPuzzle,
) -> dict[str, object]:
    """Serialize a verified ``SudokuPuzzle`` into a preset payload dictionary.

    Args:
        preset_id: Stable slug-like preset identifier.
        name: Human-readable display label for the preset selector.
        difficulty: Human-readable difficulty label (e.g. ``"easy"``, ``"hard"``).
        puzzle: Verified immutable :class:`SudokuPuzzle`.

    Returns:
        JSON-serializable preset dictionary with ``id``, ``name``, ``variant``,
        ``difficulty``, ``grid``, and ``cages`` keys.
    """
    return {
        "id": preset_id,
        "name": name,
        "variant": puzzle.variant.value,
        "difficulty": difficulty,
        "grid": puzzle.to_string(),
        "cages": [cage.to_dict() for cage in puzzle.cages],
    }


_CLASSIC_EASY_PUZZLE: SudokuPuzzle = SudokuPuzzle.from_string(
    "530070000600195000098000060800060003400803001700020006060000280000419005000080079"
)

_CLASSIC_HARD_PUZZLE: SudokuPuzzle = SudokuPuzzle.from_string(
    "100007090030020008009600500005300900010080002600004000300000010040000007007000300"
)

_KILLER_EASY_CAGE_SPECS: tuple[_CageSpec, ...] = (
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

_KILLER_HARD_CAGE_SPECS: tuple[_CageSpec, ...] = (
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

_KILLER_EASY_PUZZLE: SudokuPuzzle = _build_killer_preset_puzzle(_KILLER_EASY_CAGE_SPECS)
_KILLER_HARD_PUZZLE: SudokuPuzzle = _build_killer_preset_puzzle(_KILLER_HARD_CAGE_SPECS)

SAMPLE_PRESETS: tuple[dict[str, object], ...] = (
    _serialize_preset(
        preset_id="classic-easy",
        name="Classic Easy",
        difficulty="easy",
        puzzle=_CLASSIC_EASY_PUZZLE,
    ),
    _serialize_preset(
        preset_id="classic-hard",
        name="Classic Hard (AI Escargot)",
        difficulty="hard",
        puzzle=_CLASSIC_HARD_PUZZLE,
    ),
    _serialize_preset(
        preset_id="killer-easy",
        name="Killer Easy (0 Givens)",
        difficulty="easy",
        puzzle=_KILLER_EASY_PUZZLE,
    ),
    _serialize_preset(
        preset_id="killer-hard",
        name="Killer Hard (0 Givens)",
        difficulty="hard",
        puzzle=_KILLER_HARD_PUZZLE,
    ),
)


def get_sample_presets() -> list[dict[str, object]]:
    """Return a mutable copy of the curated Classic and Killer sample presets.

    Returns:
        List of preset dictionaries containing ``id``, ``name``, ``variant``,
        ``difficulty``, ``grid``, and ``cages``.
    """
    return [
        {
            "id": preset["id"],
            "name": preset["name"],
            "variant": preset["variant"],
            "difficulty": preset["difficulty"],
            "grid": preset["grid"],
            "cages": list(preset["cages"]) if isinstance(preset["cages"], list) else [],
        }
        for preset in SAMPLE_PRESETS
    ]
