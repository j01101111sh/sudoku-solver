"""Pure-Python Classic and Killer Sudoku solver engine package.

This package intentionally has zero Django dependencies so it can be used
directly from Python, tested in isolation, or exposed via the standalone
``sudoku-solve`` CLI.
"""

from __future__ import annotations

from sudoku_engine.combinations import (
    CAGE_COMBINATION_MASKS,
    digits_to_mask,
    get_cage_combination_masks,
    get_cage_combinations,
    mask_to_digits,
)
from sudoku_engine.constraints import (
    AntiKingConstraint,
    AntiKnightConstraint,
    Constraint,
    DiagonalConstraint,
    VariantModifier,
    build_houses,
    build_peer_table,
    constraints_for_modifiers,
    validate_modifier_givens,
)
from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    PuzzleValidationError,
    SolverTimeoutError,
    SudokuEngineError,
    UnsolvablePuzzleError,
)
from sudoku_engine.generator import (
    GeneratedPuzzle,
    generate_classic_puzzle,
    generate_killer_puzzle,
)
from sudoku_engine.grading import grade_puzzle
from sudoku_engine.io import (
    MAX_IMPORT_TEXT_BYTES,
    export_classic_string,
    export_killer_json,
    parse_classic_string,
    parse_killer_json,
    parse_puzzle_text,
)
from sudoku_engine.logical_solver import (
    TECHNIQUE_WEIGHTS,
    LogicalSolveResult,
    get_next_hint,
    replay_steps,
    solve_logically,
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
from sudoku_engine.validation import (
    MAX_CAGE_SUM,
    MIN_CAGE_SUM,
    are_cells_contiguous,
    assert_valid_puzzle,
    canonical_puzzle_hash,
    validate_puzzle,
)

__all__ = [
    "ALL_DIGITS_MASK",
    "ALL_HOUSES",
    "BOARD_SIZE",
    "BOX_CELLS",
    "BOX_SIZE",
    "CAGE_COMBINATION_MASKS",
    "CELL_COUNT",
    "CELL_PEERS",
    "CELL_PEER_SETS",
    "COL_CELLS",
    "FULL_BOARD_SUM",
    "MAX_CAGE_SUM",
    "MAX_IMPORT_TEXT_BYTES",
    "MIN_CAGE_SUM",
    "PACKAGE_NAME",
    "ROW_CELLS",
    "TECHNIQUE_WEIGHTS",
    "AntiKingConstraint",
    "AntiKnightConstraint",
    "CandidateElimination",
    "CellCoord",
    "CellPlacement",
    "Constraint",
    "DiagonalConstraint",
    "DifficultyReport",
    "DifficultyTier",
    "GeneratedPuzzle",
    "KillerCage",
    "LogicalSolveResult",
    "NonUniquePuzzleError",
    "PuzzleValidationError",
    "PuzzleVariant",
    "SolveResult",
    "SolveStatus",
    "SolveStep",
    "SolverTelemetry",
    "SolverTimeoutError",
    "SudokuEngineError",
    "SudokuPuzzle",
    "TechniqueName",
    "UnsolvablePuzzleError",
    "VariantModifier",
    "VirtualCage",
    "__version__",
    "are_cells_contiguous",
    "assert_valid_puzzle",
    "build_houses",
    "build_peer_table",
    "canonical_puzzle_hash",
    "constraints_for_modifiers",
    "count_solutions",
    "derive_rule_of_45_cages",
    "digits_to_mask",
    "export_classic_string",
    "export_killer_json",
    "generate_classic_puzzle",
    "generate_killer_puzzle",
    "get_cage_combination_masks",
    "get_cage_combinations",
    "get_engine_info",
    "get_next_hint",
    "grade_puzzle",
    "is_valid_solution",
    "mask_to_digits",
    "parse_classic_string",
    "parse_killer_json",
    "parse_puzzle_text",
    "replay_steps",
    "solve_logically",
    "solve_puzzle",
    "validate_modifier_givens",
    "validate_puzzle",
]

PACKAGE_NAME = "sudoku_engine"
__version__ = "0.1.0"


def get_engine_info() -> dict[str, str]:
    """Return metadata describing the installed solver engine package.

    Returns:
        A mapping containing the package name and semantic version string.
    """
    return {
        "name": PACKAGE_NAME,
        "version": __version__,
    }
