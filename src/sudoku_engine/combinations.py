"""Precomputed Killer Sudoku cage digit-combination tables and bitmask helpers."""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from typing import Final

__all__ = [
    "CAGE_COMBINATION_MASKS",
    "digits_to_mask",
    "get_cage_combination_masks",
    "get_cage_combinations",
    "mask_to_digits",
]

_MIN_DIGIT: Final[int] = 1
_MAX_DIGIT: Final[int] = 9
_MIN_CAGE_SIZE: Final[int] = 1
_MAX_CAGE_SIZE: Final[int] = 9
_MIN_TARGET_SUM: Final[int] = 1
_MAX_TARGET_SUM: Final[int] = 45
_ALL_DIGITS_MASK: Final[int] = 0b111111111


def digits_to_mask(digits: Iterable[int]) -> int:
    """Convert an iterable of Sudoku digits (1..9) into a 9-bit bitmask.

    Bit ``d - 1`` is set for each digit ``d``. Duplicate digits in the input
    are merged idempotently.

    Args:
        digits: Iterable of integers in the inclusive range ``1..9``.

    Returns:
        A 9-bit integer mask representing the set of digits.

    Raises:
        ValueError: If any item is a boolean, non-integer, or outside ``1..9``.
    """
    mask = 0
    for digit in digits:
        if (
            isinstance(digit, bool)
            or not isinstance(digit, int)
            or not (_MIN_DIGIT <= digit <= _MAX_DIGIT)
        ):
            msg = f"Sudoku digit must be an integer between 1 and 9, got {digit!r}."
            raise ValueError(msg)
        mask |= 1 << (digit - 1)
    return mask


def mask_to_digits(mask: int) -> tuple[int, ...]:
    """Convert a 9-bit candidate mask into an ascending tuple of digits (1..9).

    Args:
        mask: Non-negative 9-bit integer mask (``0 <= mask <= 0b111111111``).

    Returns:
        Ascending tuple of digits whose corresponding bits are set in ``mask``.

    Raises:
        ValueError: If ``mask`` is a boolean, non-integer, or outside ``0..511``.
    """
    if isinstance(mask, bool) or not isinstance(mask, int) or not (0 <= mask <= _ALL_DIGITS_MASK):
        msg = f"Digit mask must be an integer between 0 and {_ALL_DIGITS_MASK}, got {mask!r}."
        raise ValueError(msg)
    return tuple(digit for digit in range(_MIN_DIGIT, _MAX_DIGIT + 1) if mask & (1 << (digit - 1)))


def _build_combination_masks() -> dict[tuple[int, int], tuple[int, ...]]:
    """Precompute valid digit-combination bitmasks for all cage sizes and sums.

    Returns:
        A dictionary mapping every ``(size, target_sum)`` pair with
        ``size in 1..9`` and ``target_sum in 1..45`` to a tuple of 9-bit masks
        ordered lexicographically by their ascending digit tuples.
    """
    buckets: dict[tuple[int, int], list[int]] = {
        (size, total): []
        for size in range(_MIN_CAGE_SIZE, _MAX_CAGE_SIZE + 1)
        for total in range(_MIN_TARGET_SUM, _MAX_TARGET_SUM + 1)
    }
    for size in range(_MIN_CAGE_SIZE, _MAX_CAGE_SIZE + 1):
        for combo in itertools.combinations(range(_MIN_DIGIT, _MAX_DIGIT + 1), size):
            total = sum(combo)
            mask = 0
            for digit in combo:
                mask |= 1 << (digit - 1)
            buckets[(size, total)].append(mask)
    return {key: tuple(masks) for key, masks in buckets.items()}


CAGE_COMBINATION_MASKS: dict[tuple[int, int], tuple[int, ...]] = _build_combination_masks()


def get_cage_combination_masks(
    size: int,
    target_sum: int,
    *,
    required_mask: int = 0,
    forbidden_mask: int = 0,
) -> tuple[int, ...]:
    """Return precomputed 9-bit digit-combination masks matching cage constraints.

    This helper is optimized for solver hot paths. Out-of-range ``size`` or
    ``target_sum`` values and conflicting ``required_mask``/``forbidden_mask``
    bits return an empty tuple without raising.

    Args:
        size: Number of cells in the cage (typically ``1..9``).
        target_sum: Desired sum of distinct digits in the cage (typically ``1..45``).
        required_mask: 9-bit mask of digits that must be present in each combination.
        forbidden_mask: 9-bit mask of digits that must not appear in any combination.

    Returns:
        Tuple of matching 9-bit digit-combination masks ordered lexicographically
        by their corresponding ascending digit tuples.

    Raises:
        ValueError: If ``required_mask`` or ``forbidden_mask`` is outside ``0..511``
            or is not an integer (booleans are rejected).
    """
    if (
        isinstance(required_mask, bool)
        or not isinstance(required_mask, int)
        or not (0 <= required_mask <= _ALL_DIGITS_MASK)
    ):
        msg = (
            "required_mask must be an integer between 0 and "
            f"{_ALL_DIGITS_MASK}, got {required_mask!r}."
        )
        raise ValueError(msg)
    if (
        isinstance(forbidden_mask, bool)
        or not isinstance(forbidden_mask, int)
        or not (0 <= forbidden_mask <= _ALL_DIGITS_MASK)
    ):
        msg = (
            "forbidden_mask must be an integer between 0 and "
            f"{_ALL_DIGITS_MASK}, got {forbidden_mask!r}."
        )
        raise ValueError(msg)

    if isinstance(size, bool) or isinstance(target_sum, bool):
        return ()

    if required_mask & forbidden_mask:
        return ()

    base_masks = CAGE_COMBINATION_MASKS.get((size, target_sum))
    if not base_masks:
        return ()

    if required_mask == 0 and forbidden_mask == 0:
        return base_masks

    return tuple(
        mask
        for mask in base_masks
        if (mask & required_mask) == required_mask and (mask & forbidden_mask) == 0
    )


def get_cage_combinations(
    size: int,
    target_sum: int,
    *,
    include: Iterable[int] = (),
    exclude: Iterable[int] = (),
) -> tuple[tuple[int, ...], ...]:
    """Return sorted tuples of distinct digits forming a valid Killer cage sum.

    Validates that ``size`` is in ``1..9``, ``target_sum`` is in ``1..45``, and
    every digit in ``include`` and ``exclude`` is in ``1..9``. When constraints
    are structurally valid but mathematically unsatisfiable (for example an
    impossible sum for the given size, or an overlap between ``include`` and
    ``exclude``), an empty tuple ``()`` is returned cleanly.

    Args:
        size: Number of cells in the cage (``1..9``).
        target_sum: Desired sum of distinct digits in the cage (``1..45``).
        include: Digits that must appear in every returned combination.
        exclude: Digits that must not appear in any returned combination.

    Returns:
        Lexicographically sorted tuple of ascending digit tuples satisfying all
        constraints.

    Raises:
        ValueError: If ``size`` is outside ``1..9``, ``target_sum`` is outside
            ``1..45``, or any digit in ``include``/``exclude`` is outside ``1..9``.
    """
    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or not (_MIN_CAGE_SIZE <= size <= _MAX_CAGE_SIZE)
    ):
        msg = f"Cage size must be an integer between 1 and 9, got {size!r}."
        raise ValueError(msg)
    if (
        isinstance(target_sum, bool)
        or not isinstance(target_sum, int)
        or not (_MIN_TARGET_SUM <= target_sum <= _MAX_TARGET_SUM)
    ):
        msg = f"Target sum must be an integer between 1 and 45, got {target_sum!r}."
        raise ValueError(msg)

    required_mask = digits_to_mask(include)
    forbidden_mask = digits_to_mask(exclude)
    masks = get_cage_combination_masks(
        size,
        target_sum,
        required_mask=required_mask,
        forbidden_mask=forbidden_mask,
    )
    return tuple(mask_to_digits(mask) for mask in masks)
