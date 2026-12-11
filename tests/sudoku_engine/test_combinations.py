"""Unit tests for Killer Sudoku cage combination tables and bitmask helpers."""

from __future__ import annotations

import pytest

from sudoku_engine.combinations import (
    CAGE_COMBINATION_MASKS,
    digits_to_mask,
    get_cage_combination_masks,
    get_cage_combinations,
    mask_to_digits,
)
from sudoku_engine.models import ALL_DIGITS_MASK


def test_digits_to_mask_encodes_expected_bits() -> None:
    """Verify digits 1..9 map to bits 0..8 and duplicates merge idempotently."""
    assert digits_to_mask(()) == 0
    for digit in range(1, 10):
        assert digits_to_mask([digit]) == 1 << (digit - 1)
    assert digits_to_mask([1, 3, 9]) == (1 << 0) | (1 << 2) | (1 << 8)
    assert digits_to_mask([4, 2, 4, 2]) == digits_to_mask([2, 4])
    assert digits_to_mask(range(1, 10)) == ALL_DIGITS_MASK


@pytest.mark.parametrize("bad_digit", [0, -1, 10, 99, True, False])
def test_digits_to_mask_rejects_invalid_digits(bad_digit: int) -> None:
    """Verify digits outside 1..9 and booleans raise ValueError."""
    with pytest.raises(ValueError, match="Sudoku digit"):
        digits_to_mask([bad_digit])


def test_mask_to_digits_decodes_ascending_tuples() -> None:
    """Verify 9-bit masks decode to strictly ascending digit tuples."""
    assert mask_to_digits(0) == ()
    assert mask_to_digits(0b000000001) == (1,)
    assert mask_to_digits(0b100000000) == (9,)
    assert mask_to_digits(0b101000101) == (1, 3, 7, 9)
    assert mask_to_digits(ALL_DIGITS_MASK) == (1, 2, 3, 4, 5, 6, 7, 8, 9)


@pytest.mark.parametrize("bad_mask", [-1, 512, 1024, True, False])
def test_mask_to_digits_rejects_invalid_masks(bad_mask: int) -> None:
    """Verify out-of-range masks and booleans raise ValueError."""
    with pytest.raises(ValueError, match="Digit mask"):
        mask_to_digits(bad_mask)


def test_precomputed_table_covers_all_sizes_sums_and_511_subsets() -> None:
    """Verify CAGE_COMBINATION_MASKS has 405 entries partitioning all 511 subsets."""
    assert len(CAGE_COMBINATION_MASKS) == 9 * 45

    all_masks: list[int] = []
    for size in range(1, 10):
        for target_sum in range(1, 46):
            masks = CAGE_COMBINATION_MASKS[(size, target_sum)]
            decoded = tuple(mask_to_digits(mask) for mask in masks)
            assert decoded == tuple(sorted(decoded))
            for mask, digits in zip(masks, decoded, strict=True):
                assert mask.bit_count() == size
                assert len(digits) == size
                assert sum(digits) == target_sum
                assert digits_to_mask(digits) == mask
            all_masks.extend(masks)

    assert len(all_masks) == 511
    assert len(set(all_masks)) == 511


def test_unique_and_impossible_cage_combinations() -> None:
    """Verify classic Killer Sudoku unique combinations and impossible sums."""
    assert get_cage_combinations(1, 7) == ((7,),)
    assert get_cage_combinations(2, 3) == ((1, 2),)
    assert get_cage_combinations(2, 4) == ((1, 3),)
    assert get_cage_combinations(2, 16) == ((7, 9),)
    assert get_cage_combinations(2, 17) == ((8, 9),)
    assert get_cage_combinations(3, 6) == ((1, 2, 3),)
    assert get_cage_combinations(3, 24) == ((7, 8, 9),)
    assert get_cage_combinations(9, 45) == ((1, 2, 3, 4, 5, 6, 7, 8, 9),)

    assert get_cage_combinations(2, 2) == ()
    assert get_cage_combinations(2, 18) == ()
    assert get_cage_combinations(3, 5) == ()
    assert get_cage_combinations(3, 25) == ()
    assert get_cage_combinations(9, 44) == ()


def test_get_cage_combinations_include_and_exclude_filtering() -> None:
    """Verify include/exclude filters produce sorted exact digit combinations."""
    all_3_15 = get_cage_combinations(3, 15)
    assert all_3_15 == (
        (1, 5, 9),
        (1, 6, 8),
        (2, 4, 9),
        (2, 5, 8),
        (2, 6, 7),
        (3, 4, 8),
        (3, 5, 7),
        (4, 5, 6),
    )

    without_9 = get_cage_combinations(3, 15, exclude=(9,))
    assert without_9 == (
        (1, 6, 8),
        (2, 5, 8),
        (2, 6, 7),
        (3, 4, 8),
        (3, 5, 7),
        (4, 5, 6),
    )

    with_2_without_9 = get_cage_combinations(3, 15, include=[2], exclude=[9])
    assert with_2_without_9 == ((2, 5, 8), (2, 6, 7))

    exact_with_two = get_cage_combinations(3, 15, include=(2, 5))
    assert exact_with_two == ((2, 5, 8),)


def test_get_cage_combinations_conflict_and_unsatisfiable_return_empty() -> None:
    """Verify overlapping include/exclude or unsatisfiable constraints return ()."""
    assert get_cage_combinations(3, 15, include=[5], exclude=[5]) == ()
    assert get_cage_combinations(2, 10, include=[5]) == ()
    assert get_cage_combinations(2, 10, include=[1, 2, 3]) == ()
    assert get_cage_combinations(3, 20, include=[1]) == ()


@pytest.mark.parametrize(
    ("size", "target_sum", "include", "exclude"),
    [
        (0, 10, (), ()),
        (10, 10, (), ()),
        (True, 10, (), ()),
        (2, 0, (), ()),
        (2, 46, (), ()),
        (2, False, (), ()),
        (2, 10, (0,), ()),
        (2, 10, (10,), ()),
        (2, 10, (), (0,)),
        (2, 10, (), (True,)),
    ],
)
def test_get_cage_combinations_rejects_invalid_arguments(
    size: int,
    target_sum: int,
    include: tuple[int, ...],
    exclude: tuple[int, ...],
) -> None:
    """Verify structurally invalid size, sum, or digit arguments raise ValueError."""
    with pytest.raises(ValueError):
        get_cage_combinations(size, target_sum, include=include, exclude=exclude)


def test_get_cage_combination_masks_fast_path_and_filtering() -> None:
    """Verify bitmask lookup supports required/forbidden masks and edge inputs."""
    unfiltered = get_cage_combination_masks(3, 15)
    assert unfiltered is CAGE_COMBINATION_MASKS[(3, 15)]

    req_2 = digits_to_mask([2])
    forb_9 = digits_to_mask([9])
    filtered = get_cage_combination_masks(3, 15, required_mask=req_2, forbidden_mask=forb_9)
    assert tuple(mask_to_digits(mask) for mask in filtered) == ((2, 5, 8), (2, 6, 7))

    assert get_cage_combination_masks(3, 15, required_mask=req_2, forbidden_mask=req_2) == ()
    assert get_cage_combination_masks(0, 5) == ()
    assert get_cage_combination_masks(10, 45) == ()
    assert get_cage_combination_masks(2, 0) == ()
    assert get_cage_combination_masks(2, 46) == ()
    assert get_cage_combination_masks(True, 5) == ()
    assert get_cage_combination_masks(2, False) == ()


@pytest.mark.parametrize(
    ("required_mask", "forbidden_mask"),
    [
        (-1, 0),
        (512, 0),
        (True, 0),
        (0, -1),
        (0, 512),
        (0, False),
    ],
)
def test_get_cage_combination_masks_rejects_invalid_masks(
    required_mask: int,
    forbidden_mask: int,
) -> None:
    """Verify out-of-range or boolean masks raise ValueError in mask lookup."""
    with pytest.raises(ValueError):
        get_cage_combination_masks(
            2,
            10,
            required_mask=required_mask,
            forbidden_mask=forbidden_mask,
        )
