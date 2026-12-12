"""Unit tests for composable Sudoku variant constraints and solver integration.

Covers ``DiagonalConstraint``, ``AntiKnightConstraint``, ``AntiKingConstraint``,
peer/house builders, ``SudokuPuzzle`` modifier serialization, ``validate_puzzle``
conflict detection, ``canonical_puzzle_hash`` distinctness, exact solving and
uniqueness, logical solving with ``replay_steps`` soundness, and
``is_valid_solution``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, cast

import pytest

import sudoku_engine
from sudoku_engine import (
    ALL_HOUSES,
    CELL_PEERS,
    AntiKingConstraint,
    AntiKnightConstraint,
    CellCoord,
    CellPlacement,
    Constraint,
    DiagonalConstraint,
    KillerCage,
    PuzzleValidationError,
    PuzzleVariant,
    SolveStatus,
    SolveStep,
    SudokuPuzzle,
    TechniqueName,
    VariantModifier,
    build_houses,
    build_peer_table,
    canonical_puzzle_hash,
    constraints_for_modifiers,
    count_solutions,
    get_next_hint,
    is_valid_solution,
    replay_steps,
    solve_logically,
    solve_puzzle,
    validate_modifier_givens,
    validate_puzzle,
)
from sudoku_engine.constraints import ANTI_DIAGONAL, MAIN_DIAGONAL
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    parse_solution_grid,
)

# ---------------------------------------------------------------------------
# Verified variant fixtures
# ---------------------------------------------------------------------------

DIAGONAL_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "123456789456789123789123456935241867617538294842697531298314675371865942564972318"
)
DIAGONAL_GRID: tuple[int, ...] = tuple(
    int(ch)
    for ch in "000450000006089003000000000935040067000008004000000000000000000070000900560000010"
)

ANTI_KNIGHT_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "123456789987312456465798213251983674734621598896574132512849367378265941649137825"
)
ANTI_KNIGHT_GRID: tuple[int, ...] = tuple(
    int(ch)
    for ch in "000000080000000000005000000001080070030021000000500000000009000000005000600100000"
)

ANTI_KING_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "123456789785293146469187235812534697374962518596718324641825973937641852258379461"
)
ANTI_KING_GRID: tuple[int, ...] = tuple(
    int(ch)
    for ch in "100000089000003040009000000000000007000002500090700000000020003000640800008070060"
)

KNIGHT_KING_SOLUTION: tuple[int, ...] = parse_solution_grid(
    "123456789456789123789123456234567891567891234891234567345678912678912345912345678"
)
KNIGHT_KING_GRID: tuple[int, ...] = tuple(
    int(ch)
    for ch in "000000700000000100000000000000000000000000000800000560340000000000002000000000000"
)


def _build_killer_diagonal_puzzle() -> SudokuPuzzle:
    """Build a full-coverage Killer + Diagonal puzzle uniquely solved by ``DIAGONAL_SOLUTION``."""
    raw_cages: list[list[tuple[int, int]]] = []
    for col in range(9):
        raw_cages.append([(0, col), (1, col)])
    for row in (2, 3):
        raw_cages.append([(row, 0), (row, 1), (row, 2)])
        raw_cages.append([(row, 3), (row, 4)])
        raw_cages.append([(row, 5), (row, 6)])
        raw_cages.append([(row, 7), (row, 8)])
    for col in range(9):
        raw_cages.append([(4, col), (5, col)])
    for row in (6, 7):
        raw_cages.append([(row, 0), (row, 1)])
        raw_cages.append([(row, 2), (row, 3)])
        raw_cages.append([(row, 4), (row, 5)])
        raw_cages.append([(row, 6), (row, 7), (row, 8)])
    raw_cages.append([(8, 0), (8, 1), (8, 2)])
    raw_cages.append([(8, 3), (8, 4), (8, 5)])
    raw_cages.append([(8, 6), (8, 7), (8, 8)])

    cages = tuple(
        KillerCage(
            cells=tuple(CellCoord(row=row, col=col) for row, col in coords),
            target_sum=sum(DIAGONAL_SOLUTION[row * 9 + col] for row, col in coords),
        )
        for coords in raw_cages
    )
    return SudokuPuzzle(
        grid=DIAGONAL_GRID,
        variant=PuzzleVariant.KILLER,
        cages=cages,
        modifiers=frozenset({VariantModifier.DIAGONAL}),
    )


# ---------------------------------------------------------------------------
# Public API & constraint implementation tests
# ---------------------------------------------------------------------------


def test_public_exports() -> None:
    """Verify all constraint types and helpers are re-exported from ``sudoku_engine``."""
    expected = {
        "VariantModifier",
        "Constraint",
        "DiagonalConstraint",
        "AntiKnightConstraint",
        "AntiKingConstraint",
        "build_peer_table",
        "build_houses",
        "constraints_for_modifiers",
        "validate_modifier_givens",
    }
    assert expected.issubset(set(sudoku_engine.__all__))
    assert Constraint is not None


def test_diagonal_constraint_peers_houses_and_validation() -> None:
    """Verify ``DiagonalConstraint`` peers, extra houses, and given validation."""
    constraint = DiagonalConstraint()
    assert constraint.modifier is VariantModifier.DIAGONAL
    assert constraint.extra_houses() == (MAIN_DIAGONAL, ANTI_DIAGONAL)

    # Center cell belongs to both diagonals: 16 unique diagonal peers.
    center_peers = constraint.peers_for(40)
    assert len(center_peers) == 16
    assert 40 not in center_peers
    assert center_peers == (frozenset(MAIN_DIAGONAL) | frozenset(ANTI_DIAGONAL)) - {40}

    # Main diagonal corner (R1C1) has 8 peers; anti-diagonal corner (R1C9) has 8 peers.
    assert constraint.peers_for(0) == frozenset(MAIN_DIAGONAL) - {0}
    assert constraint.peers_for(8) == frozenset(ANTI_DIAGONAL) - {8}

    # Off-diagonal cell (R1C2) has no diagonal peers.
    assert constraint.peers_for(1) == frozenset()

    for bad_idx in (-1, 81, True):
        with pytest.raises(ValueError, match="Cell index"):
            constraint.peers_for(bad_idx)

    # Valid givens on diagonals produce no errors.
    assert constraint.validate_givens(DIAGONAL_SOLUTION) == ()
    assert constraint.validate_givens((0,) * 80) == ()

    # Duplicate on main diagonal and anti-diagonal are both reported.
    grid = [0] * 81
    grid[0] = 5  # R1C1 (main)
    grid[40] = 5  # R5C5 (main + anti)
    grid[8] = 5  # R1C9 (anti)
    errors = constraint.validate_givens(grid)
    assert len(errors) == 2
    assert any("main diagonal" in err for err in errors)
    assert any("anti-diagonal" in err for err in errors)


def test_anti_knight_constraint_peers_houses_and_validation() -> None:
    """Verify ``AntiKnightConstraint`` geometry, symmetry, and given conflict checks."""
    constraint = AntiKnightConstraint()
    assert constraint.modifier is VariantModifier.ANTI_KNIGHT
    assert constraint.extra_houses() == ()

    # Corner R1C1 has exactly 2 knight-move peers: R2C3 (11) and R3C2 (19).
    assert constraint.peers_for(0) == frozenset({11, 19})
    # Center R5C5 has 8 knight-move peers.
    assert len(constraint.peers_for(40)) == 8
    assert 40 not in constraint.peers_for(40)

    # Symmetry across all 81 cells.
    for idx in range(81):
        for peer in constraint.peers_for(idx):
            assert idx in constraint.peers_for(peer)

    with pytest.raises(ValueError, match="Cell index"):
        constraint.peers_for(81)

    assert constraint.validate_givens(ANTI_KNIGHT_SOLUTION) == ()

    grid = [0] * 81
    grid[0] = 7  # R1C1
    grid[11] = 7  # R2C3 (knight move)
    errors = constraint.validate_givens(grid)
    assert len(errors) == 1
    assert "Anti-knight conflict" in errors[0]
    assert "R1C1" in errors[0] and "R2C3" in errors[0]


def test_anti_king_constraint_peers_houses_and_validation() -> None:
    """Verify ``AntiKingConstraint`` geometry, symmetry, and given conflict checks."""
    constraint = AntiKingConstraint()
    assert constraint.modifier is VariantModifier.ANTI_KING
    assert constraint.extra_houses() == ()

    # Corner R1C1 has 3 king-move peers: R1C2 (1), R2C1 (9), R2C2 (10).
    assert constraint.peers_for(0) == frozenset({1, 9, 10})
    # Top edge R1C5 (4) has 5 king-move peers.
    assert len(constraint.peers_for(4)) == 5
    # Center R5C5 (40) has 8 king-move peers.
    assert len(constraint.peers_for(40)) == 8

    for idx in range(81):
        for peer in constraint.peers_for(idx):
            assert idx in constraint.peers_for(peer)

    with pytest.raises(ValueError, match="Cell index"):
        constraint.peers_for(-1)

    assert constraint.validate_givens(ANTI_KING_SOLUTION) == ()

    grid = [0] * 81
    grid[20] = 4  # R3C3
    grid[30] = 4  # R4C4 (diagonal king move across boxes)
    errors = constraint.validate_givens(grid)
    assert len(errors) == 1
    assert "Anti-king conflict" in errors[0]
    assert "R3C3" in errors[0] and "R4C4" in errors[0]


def test_peer_table_house_builders_and_registry() -> None:
    """Verify ``build_peer_table``, ``build_houses``, and ``constraints_for_modifiers``."""
    # Empty modifiers return precomputed singletons directly.
    assert build_peer_table(()) is CELL_PEERS
    assert build_houses(()) is ALL_HOUSES

    # Anti-Knight / Anti-King add no extra 9-cell houses.
    assert build_houses((VariantModifier.ANTI_KNIGHT,)) is ALL_HOUSES
    assert build_houses((VariantModifier.ANTI_KING,)) is ALL_HOUSES

    # Diagonal adds 2 extra houses (29 total).
    diag_houses = build_houses((VariantModifier.DIAGONAL,))
    assert len(diag_houses) == 29
    assert diag_houses[:27] == ALL_HOUSES
    assert diag_houses[27:] == (MAIN_DIAGONAL, ANTI_DIAGONAL)

    # Combined peer table strictly expands classic peers and remains symmetric.
    combined_peers = build_peer_table((VariantModifier.DIAGONAL, VariantModifier.ANTI_KNIGHT))
    assert len(combined_peers) == 81
    for idx in range(81):
        assert idx not in combined_peers[idx]
        assert set(CELL_PEERS[idx]).issubset(combined_peers[idx])
        for peer in combined_peers[idx]:
            assert idx in combined_peers[peer]
    # Center cell (40): 20 classic + 12 extra diagonal + 8 knight = 40 peers.
    assert len(combined_peers[40]) == 40

    # Ordering and deduplication in constraints_for_modifiers.
    resolved = constraints_for_modifiers(
        [VariantModifier.DIAGONAL, VariantModifier.ANTI_KING, VariantModifier.DIAGONAL]
    )
    assert [c.modifier for c in resolved] == [
        VariantModifier.ANTI_KING,
        VariantModifier.DIAGONAL,
    ]

    with pytest.raises(ValueError, match="Unsupported variant modifier"):
        constraints_for_modifiers(cast(Any, ["invalid"]))


# ---------------------------------------------------------------------------
# Validation, serialization, and canonical hashing tests
# ---------------------------------------------------------------------------


def test_validate_puzzle_rejects_modifier_conflicts() -> None:
    """Verify ``validate_puzzle`` rejects Diagonal, Anti-Knight, and Anti-King conflicts."""
    # Diagonal conflict (R1C1 and R5C5 in different rows/cols/boxes).
    diag_grid = [0] * 81
    diag_grid[0] = 3
    diag_grid[40] = 3
    plain_diag = SudokuPuzzle(grid=tuple(diag_grid))
    mod_diag = SudokuPuzzle(grid=tuple(diag_grid), modifiers=frozenset({VariantModifier.DIAGONAL}))
    assert validate_puzzle(plain_diag) == ()
    diag_errors = validate_puzzle(mod_diag)
    assert len(diag_errors) == 1
    assert "main diagonal" in diag_errors[0]

    # Anti-Knight conflict (R1C2 and R2C4 in different rows/cols/boxes).
    knight_grid = [0] * 81
    knight_grid[1] = 8
    knight_grid[12] = 8
    plain_knight = SudokuPuzzle(grid=tuple(knight_grid))
    mod_knight = SudokuPuzzle(
        grid=tuple(knight_grid), modifiers=frozenset({VariantModifier.ANTI_KNIGHT})
    )
    assert validate_puzzle(plain_knight) == ()
    knight_errors = validate_puzzle(mod_knight)
    assert len(knight_errors) == 1
    assert "Anti-knight conflict" in knight_errors[0]

    # Anti-King conflict (R3C3 and R4C4 in different rows/cols/boxes).
    king_grid = [0] * 81
    king_grid[20] = 6
    king_grid[30] = 6
    plain_king = SudokuPuzzle(grid=tuple(king_grid))
    mod_king = SudokuPuzzle(grid=tuple(king_grid), modifiers=frozenset({VariantModifier.ANTI_KING}))
    assert validate_puzzle(plain_king) == ()
    king_errors = validate_puzzle(mod_king)
    assert len(king_errors) == 1
    assert "Anti-king conflict" in king_errors[0]

    # validate_modifier_givens aggregates across multiple modifiers.
    both_errors = validate_modifier_givens(
        king_grid, (VariantModifier.DIAGONAL, VariantModifier.ANTI_KING)
    )
    assert len(both_errors) == 2


def test_puzzle_dict_roundtrip_with_modifiers() -> None:
    """Verify ``SudokuPuzzle.from_dict`` and ``to_dict`` handle ``modifiers`` cleanly."""
    plain_dict = CLASSIC_EASY.to_dict()
    assert "modifiers" not in plain_dict
    assert SudokuPuzzle.from_dict(plain_dict) == CLASSIC_EASY

    mod_puzzle = SudokuPuzzle(
        grid=DIAGONAL_GRID,
        modifiers=frozenset({VariantModifier.DIAGONAL, VariantModifier.ANTI_KING}),
    )
    payload = mod_puzzle.to_dict()
    assert payload["modifiers"] == ["anti_king", "diagonal"]
    restored = SudokuPuzzle.from_dict(payload)
    assert restored == mod_puzzle

    with pytest.raises(PuzzleValidationError, match="Unsupported variant modifier"):
        SudokuPuzzle.from_dict({"grid": CLASSIC_EASY.to_string(), "modifiers": ["windoku"]})

    with pytest.raises(PuzzleValidationError, match="sequence or set"):
        SudokuPuzzle.from_dict({"grid": CLASSIC_EASY.to_string(), "modifiers": "diagonal"})


def test_canonical_puzzle_hash_modifiers_distinctness_and_backwards_compat() -> None:
    """Verify modifier hashes are distinct while empty modifiers match the original hash."""
    base_puzzle = SudokuPuzzle(grid=DIAGONAL_GRID)
    explicit_empty = SudokuPuzzle(grid=DIAGONAL_GRID, modifiers=frozenset())

    # Exact backwards compatibility: payload without "modifiers" key.
    legacy_payload = {
        "variant": "classic",
        "grid": list(DIAGONAL_GRID),
        "cages": [],
    }
    legacy_hash = hashlib.sha256(
        json.dumps(legacy_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert canonical_puzzle_hash(base_puzzle) == legacy_hash
    assert canonical_puzzle_hash(explicit_empty) == legacy_hash

    h_diag = canonical_puzzle_hash(
        SudokuPuzzle(grid=DIAGONAL_GRID, modifiers=frozenset({VariantModifier.DIAGONAL}))
    )
    h_knight = canonical_puzzle_hash(
        SudokuPuzzle(grid=DIAGONAL_GRID, modifiers=frozenset({VariantModifier.ANTI_KNIGHT}))
    )
    h_king = canonical_puzzle_hash(
        SudokuPuzzle(grid=DIAGONAL_GRID, modifiers=frozenset({VariantModifier.ANTI_KING}))
    )
    h_combo_a = canonical_puzzle_hash(
        SudokuPuzzle(
            grid=DIAGONAL_GRID,
            modifiers=frozenset({VariantModifier.DIAGONAL, VariantModifier.ANTI_KNIGHT}),
        )
    )
    h_combo_b = canonical_puzzle_hash(
        SudokuPuzzle(
            grid=DIAGONAL_GRID,
            modifiers=frozenset({VariantModifier.ANTI_KNIGHT, VariantModifier.DIAGONAL}),
        )
    )

    assert h_combo_a == h_combo_b
    assert len({legacy_hash, h_diag, h_knight, h_king, h_combo_a}) == 5


# ---------------------------------------------------------------------------
# Exact solver & uniqueness tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("grid", "modifiers", "expected_solution"),
    [
        pytest.param(
            DIAGONAL_GRID,
            frozenset({VariantModifier.DIAGONAL}),
            DIAGONAL_SOLUTION,
            id="classic-diagonal",
        ),
        pytest.param(
            ANTI_KNIGHT_GRID,
            frozenset({VariantModifier.ANTI_KNIGHT}),
            ANTI_KNIGHT_SOLUTION,
            id="classic-anti-knight",
        ),
        pytest.param(
            ANTI_KING_GRID,
            frozenset({VariantModifier.ANTI_KING}),
            ANTI_KING_SOLUTION,
            id="classic-anti-king",
        ),
        pytest.param(
            KNIGHT_KING_GRID,
            frozenset({VariantModifier.ANTI_KNIGHT, VariantModifier.ANTI_KING}),
            KNIGHT_KING_SOLUTION,
            id="classic-anti-knight-and-anti-king",
        ),
    ],
)
def test_exact_solve_and_uniqueness_for_classic_variants(
    grid: tuple[int, ...],
    modifiers: frozenset[VariantModifier],
    expected_solution: tuple[int, ...],
) -> None:
    """Verify exact solving finds a unique solution under modifiers that is ambiguous without."""
    plain_puzzle = SudokuPuzzle(grid=grid)
    plain_result = count_solutions(plain_puzzle, limit=2, timeout_seconds=5.0)
    assert plain_result.status is SolveStatus.SOLVED_MULTIPLE

    variant_puzzle = SudokuPuzzle(grid=grid, modifiers=modifiers)
    result = solve_puzzle(variant_puzzle, max_solutions=2, timeout_seconds=5.0)
    assert result.status is SolveStatus.SOLVED_UNIQUE
    assert result.is_unique
    assert result.solution == expected_solution
    assert is_valid_solution(variant_puzzle, expected_solution)


def test_exact_solve_and_uniqueness_for_killer_diagonal() -> None:
    """Verify Killer + Diagonal puzzles solve uniquely and satisfy all cage and diagonal rules."""
    puzzle = _build_killer_diagonal_puzzle()
    assert validate_puzzle(puzzle) == ()

    result = solve_puzzle(puzzle, max_solutions=2, timeout_seconds=5.0)
    assert result.status is SolveStatus.SOLVED_UNIQUE
    assert result.solution == DIAGONAL_SOLUTION
    assert is_valid_solution(puzzle, DIAGONAL_SOLUTION)


def test_classic_solution_becomes_unsolvable_when_modifier_forbids_it() -> None:
    """Verify a uniquely solvable Classic puzzle becomes unsolvable under a conflicting modifier."""
    # CLASSIC_EASY has valid givens under ANTI_KING? Check a puzzle whose givens are valid
    # under DIAGONAL but whose unique Classic solution violates DIAGONAL.
    assert (
        validate_puzzle(
            SudokuPuzzle(grid=CLASSIC_EASY.grid, modifiers=frozenset({VariantModifier.DIAGONAL}))
        )
        == ()
    )
    assert not is_valid_solution(
        SudokuPuzzle(grid=CLASSIC_EASY.grid, modifiers=frozenset({VariantModifier.DIAGONAL})),
        CLASSIC_EASY_SOLUTION,
    )
    res = solve_puzzle(
        SudokuPuzzle(grid=CLASSIC_EASY.grid, modifiers=frozenset({VariantModifier.DIAGONAL})),
        max_solutions=2,
        timeout_seconds=5.0,
    )
    assert res.status is SolveStatus.UNSOLVABLE
    assert res.solution is None


# ---------------------------------------------------------------------------
# Logical solver & replay soundness tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("puzzle", "expected_solution"),
    [
        pytest.param(
            SudokuPuzzle(grid=DIAGONAL_GRID, modifiers=frozenset({VariantModifier.DIAGONAL})),
            DIAGONAL_SOLUTION,
            id="logical-classic-diagonal",
        ),
        pytest.param(
            SudokuPuzzle(grid=ANTI_KNIGHT_GRID, modifiers=frozenset({VariantModifier.ANTI_KNIGHT})),
            ANTI_KNIGHT_SOLUTION,
            id="logical-classic-anti-knight",
        ),
        pytest.param(
            SudokuPuzzle(grid=ANTI_KING_GRID, modifiers=frozenset({VariantModifier.ANTI_KING})),
            ANTI_KING_SOLUTION,
            id="logical-classic-anti-king",
        ),
        pytest.param(
            SudokuPuzzle(
                grid=KNIGHT_KING_GRID,
                modifiers=frozenset({VariantModifier.ANTI_KNIGHT, VariantModifier.ANTI_KING}),
            ),
            KNIGHT_KING_SOLUTION,
            id="logical-classic-knight-king",
        ),
        pytest.param(
            _build_killer_diagonal_puzzle(),
            DIAGONAL_SOLUTION,
            id="logical-killer-diagonal",
        ),
    ],
)
def test_solve_logically_and_replay_steps_soundness(
    puzzle: SudokuPuzzle,
    expected_solution: tuple[int, ...],
) -> None:
    """Verify ``solve_logically`` and ``replay_steps`` produce sound solutions under modifiers."""
    result = solve_logically(puzzle, allow_fallback=True, timeout_seconds=5.0)
    assert result.solved
    assert result.final_grid == expected_solution

    replayed = replay_steps(puzzle, result.steps)
    assert replayed == expected_solution
    assert is_valid_solution(puzzle, replayed)


def test_logical_solver_detects_diagonal_hidden_single() -> None:
    """Verify ``get_next_hint`` detects a Hidden Single on the main diagonal."""
    grid = [0] * 81
    # Place 2..7 along the main diagonal (R2C2..R7C7), leaving R1C1, R8C8, R9C9 empty.
    grid[10] = 2  # R2C2
    grid[20] = 3  # R3C3
    grid[30] = 4  # R4C4
    grid[40] = 5  # R5C5
    grid[50] = 6  # R6C6
    grid[60] = 7  # R7C7
    # Place 1 at R8C7 (box 9, off both diagonals) to eliminate 1 from R8C8 and R9C9,
    # leaving R1C1 (candidates {1, 8, 9}) as the sole cell on the main diagonal for digit 1.
    grid[69] = 1

    puzzle = SudokuPuzzle(grid=tuple(grid), modifiers=frozenset({VariantModifier.DIAGONAL}))
    assert validate_puzzle(puzzle) == ()

    step = get_next_hint(puzzle, allow_fallback=False)
    assert step is not None
    assert step.technique is TechniqueName.HIDDEN_SINGLE
    assert "main diagonal" in step.explanation
    assert step.placements == (CellPlacement(coord=CellCoord(row=0, col=0), digit=1),)

    replayed = replay_steps(puzzle, (step,))
    assert replayed[0] == 1


def test_replay_steps_rejects_modifier_peer_violation() -> None:
    """Verify ``replay_steps`` raises ``ValueError`` on a placement violating modifier peers."""
    # Place 5 at R1C1 (0); knight-move peer R2C3 (11) cannot also receive 5.
    grid = [0] * 81
    grid[0] = 5
    puzzle = SudokuPuzzle(grid=tuple(grid), modifiers=frozenset({VariantModifier.ANTI_KNIGHT}))
    bad_step = SolveStep(
        technique=TechniqueName.NAKED_SINGLE,
        difficulty_weight=2,
        placements=(CellPlacement(coord=CellCoord(row=1, col=2), digit=5),),
        eliminations=(),
        highlight_cells=(CellCoord(row=1, col=2),),
        highlight_cages=(),
        explanation="Invalid knight-conflict placement.",
    )
    with pytest.raises(ValueError, match="inconsistent"):
        replay_steps(puzzle, (bad_step,))


# ---------------------------------------------------------------------------
# is_valid_solution tests
# ---------------------------------------------------------------------------


def test_is_valid_solution_enforces_all_modifiers() -> None:
    """Verify ``is_valid_solution`` accepts valid variant grids and rejects violations."""
    assert is_valid_solution(CLASSIC_EASY, CLASSIC_EASY_SOLUTION)

    # CLASSIC_EASY_SOLUTION violates DIAGONAL, ANTI_KNIGHT, and ANTI_KING.
    for modifier in (
        VariantModifier.DIAGONAL,
        VariantModifier.ANTI_KNIGHT,
        VariantModifier.ANTI_KING,
    ):
        strict_puzzle = SudokuPuzzle(grid=(0,) * 81, modifiers=frozenset({modifier}))
        assert not is_valid_solution(strict_puzzle, CLASSIC_EASY_SOLUTION)

    # Each curated variant solution passes its own modifier check.
    assert is_valid_solution(
        SudokuPuzzle(modifiers=frozenset({VariantModifier.DIAGONAL})),
        DIAGONAL_SOLUTION,
    )
    assert is_valid_solution(
        SudokuPuzzle(modifiers=frozenset({VariantModifier.ANTI_KNIGHT})),
        ANTI_KNIGHT_SOLUTION,
    )
    assert is_valid_solution(
        SudokuPuzzle(modifiers=frozenset({VariantModifier.ANTI_KING})),
        ANTI_KING_SOLUTION,
    )
    assert is_valid_solution(
        SudokuPuzzle(modifiers=frozenset({VariantModifier.ANTI_KNIGHT, VariantModifier.ANTI_KING})),
        KNIGHT_KING_SOLUTION,
    )
