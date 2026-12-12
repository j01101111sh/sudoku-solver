"""Composable variant constraint protocol and implementations for Sudoku.

Provides the :class:`VariantModifier` enum, the :class:`Constraint` protocol,
immutable implementations for Diagonal (X-Sudoku), Anti-Knight, and Anti-King
rules, and precomputed 9x9 geometry and peer/house builder helpers.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Final, Protocol

__all__ = [
    "ALL_HOUSES",
    "ANTI_DIAGONAL",
    "BOX_CELLS",
    "CELL_PEERS",
    "CELL_PEER_SETS",
    "COL_CELLS",
    "CONSTRAINT_REGISTRY",
    "MAIN_DIAGONAL",
    "ROW_CELLS",
    "AntiKingConstraint",
    "AntiKnightConstraint",
    "Constraint",
    "DiagonalConstraint",
    "VariantModifier",
    "build_houses",
    "build_peer_table",
    "constraints_for_modifiers",
    "validate_modifier_givens",
]

_BOARD_SIZE: Final[int] = 9
_BOX_SIZE: Final[int] = 3
_CELL_COUNT: Final[int] = 81

# ---------------------------------------------------------------------------
# Precomputed 9x9 board geometry
# ---------------------------------------------------------------------------

ROW_CELLS: tuple[tuple[int, ...], ...] = tuple(
    tuple(row * _BOARD_SIZE + col for col in range(_BOARD_SIZE)) for row in range(_BOARD_SIZE)
)

COL_CELLS: tuple[tuple[int, ...], ...] = tuple(
    tuple(row * _BOARD_SIZE + col for row in range(_BOARD_SIZE)) for col in range(_BOARD_SIZE)
)

BOX_CELLS: tuple[tuple[int, ...], ...] = tuple(
    tuple(
        ((box // _BOX_SIZE) * _BOX_SIZE + dr) * _BOARD_SIZE + ((box % _BOX_SIZE) * _BOX_SIZE + dc)
        for dr in range(_BOX_SIZE)
        for dc in range(_BOX_SIZE)
    )
    for box in range(_BOARD_SIZE)
)

ALL_HOUSES: tuple[tuple[int, ...], ...] = ROW_CELLS + COL_CELLS + BOX_CELLS

MAIN_DIAGONAL: tuple[int, ...] = tuple(i * _BOARD_SIZE + i for i in range(_BOARD_SIZE))
ANTI_DIAGONAL: tuple[int, ...] = tuple(
    i * _BOARD_SIZE + (_BOARD_SIZE - 1 - i) for i in range(_BOARD_SIZE)
)

_CELL_ROW: Final[tuple[int, ...]] = tuple(index // _BOARD_SIZE for index in range(_CELL_COUNT))
_CELL_COL: Final[tuple[int, ...]] = tuple(index % _BOARD_SIZE for index in range(_CELL_COUNT))
_CELL_BOX: Final[tuple[int, ...]] = tuple(
    ((index // _BOARD_SIZE) // _BOX_SIZE) * _BOX_SIZE + ((index % _BOARD_SIZE) // _BOX_SIZE)
    for index in range(_CELL_COUNT)
)

CELL_PEER_SETS: tuple[frozenset[int], ...] = tuple(
    frozenset(
        (
            set(ROW_CELLS[_CELL_ROW[index]])
            | set(COL_CELLS[_CELL_COL[index]])
            | set(BOX_CELLS[_CELL_BOX[index]])
        )
        - {index}
    )
    for index in range(_CELL_COUNT)
)

CELL_PEERS: tuple[tuple[int, ...], ...] = tuple(tuple(sorted(peers)) for peers in CELL_PEER_SETS)


def _cell_label(index: int) -> str:
    """Return the 1-indexed human-readable cell label (``R1C1``..``R9C9``)."""
    row, col = divmod(index, _BOARD_SIZE)
    return f"R{row + 1}C{col + 1}"


def _validate_cell_index(index: int) -> None:
    """Validate that ``index`` is a non-bool integer in ``0..80``."""
    if isinstance(index, bool) or not isinstance(index, int) or not (0 <= index < _CELL_COUNT):
        msg = f"Cell index must be an integer in 0..{_CELL_COUNT - 1}, got {index!r}."
        raise ValueError(msg)


def _build_diagonal_peers() -> tuple[frozenset[int], ...]:
    """Precompute main and anti-diagonal peer sets for all 81 board cells."""
    main_set = frozenset(MAIN_DIAGONAL)
    anti_set = frozenset(ANTI_DIAGONAL)
    peers: list[frozenset[int]] = []
    for index in range(_CELL_COUNT):
        cell_peers: set[int] = set()
        if index in main_set:
            cell_peers.update(main_set)
        if index in anti_set:
            cell_peers.update(anti_set)
        cell_peers.discard(index)
        peers.append(frozenset(cell_peers))
    return tuple(peers)


def _build_offset_peers(offsets: Sequence[tuple[int, int]]) -> tuple[frozenset[int], ...]:
    """Precompute peer sets for all 81 cells from relative ``(dr, dc)`` offsets."""
    peers: list[frozenset[int]] = []
    for index in range(_CELL_COUNT):
        row, col = divmod(index, _BOARD_SIZE)
        cell_peers: set[int] = set()
        for dr, dc in offsets:
            nr = row + dr
            nc = col + dc
            if 0 <= nr < _BOARD_SIZE and 0 <= nc < _BOARD_SIZE:
                cell_peers.add(nr * _BOARD_SIZE + nc)
        peers.append(frozenset(cell_peers))
    return tuple(peers)


_DIAGONAL_PEERS: Final[tuple[frozenset[int], ...]] = _build_diagonal_peers()
_KNIGHT_OFFSETS: Final[tuple[tuple[int, int], ...]] = (
    (-2, -1),
    (-2, 1),
    (-1, -2),
    (-1, 2),
    (1, -2),
    (1, 2),
    (2, -1),
    (2, 1),
)
_KING_OFFSETS: Final[tuple[tuple[int, int], ...]] = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)
_KNIGHT_PEERS: Final[tuple[frozenset[int], ...]] = _build_offset_peers(_KNIGHT_OFFSETS)
_KING_PEERS: Final[tuple[frozenset[int], ...]] = _build_offset_peers(_KING_OFFSETS)


class VariantModifier(StrEnum):
    """Composable rule modifiers applicable to Classic or Killer Sudoku puzzles."""

    DIAGONAL = "diagonal"
    ANTI_KNIGHT = "anti_knight"
    ANTI_KING = "anti_king"


class Constraint(Protocol):
    """Protocol implemented by composable Sudoku variant rule constraints."""

    @property
    def modifier(self) -> VariantModifier:
        """Return the ``VariantModifier`` identifier for this constraint."""
        ...

    def peers_for(self, index: int) -> frozenset[int]:
        """Return the flat cell indices that cannot share a digit with ``index``."""
        ...

    def extra_houses(self) -> tuple[tuple[int, ...], ...]:
        """Return any additional 9-cell uniqueness houses enforced by this constraint."""
        ...

    def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]:
        """Validate non-zero given clues in ``grid`` against this constraint."""
        ...


@dataclass(frozen=True, slots=True)
class DiagonalConstraint:
    """Diagonal (X-Sudoku) constraint enforcing uniqueness on both main diagonals."""

    modifier: VariantModifier = VariantModifier.DIAGONAL

    def peers_for(self, index: int) -> frozenset[int]:
        """Return diagonal peers for ``index`` (8 on one diagonal, 16 at center, 0 off-diagonal).

        Args:
            index: Zero-indexed flat board position in ``0..80``.

        Returns:
            Frozenset of flat indices sharing a main or anti-diagonal with ``index``.

        Raises:
            ValueError: If ``index`` is outside ``0..80`` or not a strict integer.
        """
        _validate_cell_index(index)
        return _DIAGONAL_PEERS[index]

    def extra_houses(self) -> tuple[tuple[int, ...], ...]:
        """Return the main diagonal and anti-diagonal 9-cell houses."""
        return (MAIN_DIAGONAL, ANTI_DIAGONAL)

    def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]:
        """Check that neither main diagonal contains duplicate non-zero givens.

        Args:
            grid: Row-major 81-element sequence of cell values (``0`` for empty).

        Returns:
            Tuple of human-readable error strings (empty when valid).
        """
        if len(grid) != _CELL_COUNT:
            return ()
        errors: list[str] = []
        for name, cells in (("main diagonal", MAIN_DIAGONAL), ("anti-diagonal", ANTI_DIAGONAL)):
            seen: set[int] = set()
            reported: set[int] = set()
            for idx in cells:
                digit = grid[idx]
                if digit == 0:
                    continue
                if digit in seen and digit not in reported:
                    errors.append(f"Duplicate digit {digit} on {name}.")
                    reported.add(digit)
                seen.add(digit)
        return tuple(errors)


@dataclass(frozen=True, slots=True)
class AntiKnightConstraint:
    """Anti-Knight constraint forbidding equal digits a chess knight's move apart."""

    modifier: VariantModifier = VariantModifier.ANTI_KNIGHT

    def peers_for(self, index: int) -> frozenset[int]:
        """Return all cells reachable by a knight move from ``index``.

        Args:
            index: Zero-indexed flat board position in ``0..80``.

        Returns:
            Frozenset of knight-move neighbor indices in ``0..80``.

        Raises:
            ValueError: If ``index`` is outside ``0..80`` or not a strict integer.
        """
        _validate_cell_index(index)
        return _KNIGHT_PEERS[index]

    def extra_houses(self) -> tuple[tuple[int, ...], ...]:
        """Return an empty tuple since Anti-Knight introduces no 9-cell houses."""
        return ()

    def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]:
        """Check that no two knight-move-adjacent givens share the same digit.

        Args:
            grid: Row-major 81-element sequence of cell values (``0`` for empty).

        Returns:
            Tuple of human-readable error strings (empty when valid).
        """
        if len(grid) != _CELL_COUNT:
            return ()
        errors: list[str] = []
        for idx, digit in enumerate(grid):
            if digit == 0:
                continue
            for peer in sorted(_KNIGHT_PEERS[idx]):
                if peer > idx and grid[peer] == digit:
                    errors.append(
                        f"Anti-knight conflict: duplicate digit {digit} at "
                        f"{_cell_label(idx)} and {_cell_label(peer)}."
                    )
        return tuple(errors)


@dataclass(frozen=True, slots=True)
class AntiKingConstraint:
    """Anti-King constraint forbidding equal digits a chess king's move apart."""

    modifier: VariantModifier = VariantModifier.ANTI_KING

    def peers_for(self, index: int) -> frozenset[int]:
        """Return all cells reachable by a single king move from ``index``.

        Args:
            index: Zero-indexed flat board position in ``0..80``.

        Returns:
            Frozenset of king-move neighbor indices in ``0..80``.

        Raises:
            ValueError: If ``index`` is outside ``0..80`` or not a strict integer.
        """
        _validate_cell_index(index)
        return _KING_PEERS[index]

    def extra_houses(self) -> tuple[tuple[int, ...], ...]:
        """Return an empty tuple since Anti-King introduces no 9-cell houses."""
        return ()

    def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]:
        """Check that no two king-move-adjacent givens share the same digit.

        Args:
            grid: Row-major 81-element sequence of cell values (``0`` for empty).

        Returns:
            Tuple of human-readable error strings (empty when valid).
        """
        if len(grid) != _CELL_COUNT:
            return ()
        errors: list[str] = []
        for idx, digit in enumerate(grid):
            if digit == 0:
                continue
            for peer in sorted(_KING_PEERS[idx]):
                if peer > idx and grid[peer] == digit:
                    errors.append(
                        f"Anti-king conflict: duplicate digit {digit} at "
                        f"{_cell_label(idx)} and {_cell_label(peer)}."
                    )
        return tuple(errors)


CONSTRAINT_REGISTRY: dict[VariantModifier, Constraint] = {
    VariantModifier.DIAGONAL: DiagonalConstraint(),
    VariantModifier.ANTI_KNIGHT: AntiKnightConstraint(),
    VariantModifier.ANTI_KING: AntiKingConstraint(),
}


def constraints_for_modifiers(modifiers: Iterable[VariantModifier]) -> tuple[Constraint, ...]:
    """Resolve an iterable of ``VariantModifier`` values to ordered constraints.

    Args:
        modifiers: Iterable of active ``VariantModifier`` enum members.

    Returns:
        Deduplicated tuple of :class:`Constraint` instances sorted by modifier value.

    Raises:
        ValueError: If any entry is not a registered :class:`VariantModifier`.
    """
    unique: set[VariantModifier] = set()
    for modifier in modifiers:
        if not isinstance(modifier, VariantModifier) or modifier not in CONSTRAINT_REGISTRY:
            msg = f"Unsupported variant modifier: {modifier!r}."
            raise ValueError(msg)
        unique.add(modifier)
    return tuple(CONSTRAINT_REGISTRY[mod] for mod in sorted(unique, key=lambda m: m.value))


@lru_cache(maxsize=16)
def _build_peer_table_cached(
    mod_set: frozenset[VariantModifier],
) -> tuple[tuple[int, ...], ...]:
    """Compute and cache the combined peer table for a non-empty modifier set."""
    active = constraints_for_modifiers(mod_set)
    table: list[tuple[int, ...]] = []
    for index in range(_CELL_COUNT):
        combined: set[int] = set(CELL_PEER_SETS[index])
        for constraint in active:
            combined.update(constraint.peers_for(index))
        combined.discard(index)
        table.append(tuple(sorted(combined)))
    return tuple(table)


def build_peer_table(modifiers: Iterable[VariantModifier]) -> tuple[tuple[int, ...], ...]:
    """Build the 81-cell peer lookup table combining classic and modifier peers.

    Returns :data:`CELL_PEERS` directly without allocation when ``modifiers`` is empty.

    Args:
        modifiers: Iterable of active ``VariantModifier`` values.

    Returns:
        81-element tuple mapping each cell index to its sorted peer index tuple.
    """
    mod_set = frozenset(modifiers)
    if not mod_set:
        return CELL_PEERS
    return _build_peer_table_cached(mod_set)


@lru_cache(maxsize=16)
def _build_houses_cached(
    mod_set: frozenset[VariantModifier],
) -> tuple[tuple[int, ...], ...]:
    """Compute and cache the combined house tuple for a non-empty modifier set."""
    extra: list[tuple[int, ...]] = []
    for constraint in constraints_for_modifiers(mod_set):
        extra.extend(constraint.extra_houses())
    if not extra:
        return ALL_HOUSES
    return ALL_HOUSES + tuple(extra)


def build_houses(modifiers: Iterable[VariantModifier]) -> tuple[tuple[int, ...], ...]:
    """Build the full tuple of 9-cell uniqueness houses for ``modifiers``.

    Returns :data:`ALL_HOUSES` directly when ``modifiers`` adds no extra houses.

    Args:
        modifiers: Iterable of active ``VariantModifier`` values.

    Returns:
        Tuple of 9-cell houses (27 classic houses plus any modifier houses).
    """
    mod_set = frozenset(modifiers)
    if not mod_set:
        return ALL_HOUSES
    return _build_houses_cached(mod_set)


def validate_modifier_givens(
    grid: Sequence[int],
    modifiers: Iterable[VariantModifier],
) -> tuple[str, ...]:
    """Validate given clues in ``grid`` against every active variant modifier.

    Args:
        grid: Row-major 81-element sequence of cell values (``0`` for empty).
        modifiers: Iterable of active ``VariantModifier`` values.

    Returns:
        Tuple of validation error messages across all active modifiers.
    """
    mod_set = frozenset(modifiers)
    if not mod_set or len(grid) != _CELL_COUNT:
        return ()
    errors: list[str] = []
    for constraint in constraints_for_modifiers(mod_set):
        errors.extend(constraint.validate_givens(grid))
    return tuple(errors)
