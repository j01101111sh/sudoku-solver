/**
 * Precomputed Killer Sudoku cage digit-combination lookup matching
 * `sudoku_engine.combinations.get_cage_combinations` with exact parity.
 */

const MIN_DIGIT = 1;
const MAX_DIGIT = 9;
const MIN_CAGE_SIZE = 1;
const MAX_CAGE_SIZE = 9;
const MIN_TARGET_SUM = 1;
const MAX_TARGET_SUM = 45;

/** Optional include/exclude digit constraints for {@link getKillerCombinations}. */
export interface KillerCombinationOptions {
  /** Digits (`1..9`) that must appear in every returned combination. */
  readonly include?: readonly number[];
  /** Digits (`1..9`) that must not appear in any returned combination. */
  readonly exclude?: readonly number[];
}

/**
 * Converts a list of Sudoku digits (`1..9`) into a 9-bit bitmask.
 *
 * @param digits - Iterable of integers in `1..9`.
 * @param label - Parameter name used in validation error messages.
 * @returns 9-bit integer mask with bit `d - 1` set for each digit `d`.
 * @throws {RangeError} When any digit is not an integer in `1..9`.
 */
function digitsToMask(digits: readonly number[], label: string): number {
  let mask = 0;
  for (const digit of digits) {
    if (!Number.isInteger(digit) || digit < MIN_DIGIT || digit > MAX_DIGIT) {
      throw new RangeError(
        `${label} digit must be an integer between 1 and 9, got ${String(digit)}.`,
      );
    }
    mask |= 1 << (digit - 1);
  }
  return mask;
}

/**
 * Converts a 9-bit digit mask into an ascending array of digits (`1..9`).
 *
 * @param mask - 9-bit integer mask.
 * @returns Ascending array of digits whose bits are set.
 */
function maskToDigits(mask: number): readonly number[] {
  const digits: number[] = [];
  for (let digit = MIN_DIGIT; digit <= MAX_DIGIT; digit += 1) {
    if ((mask & (1 << (digit - 1))) !== 0) {
      digits.push(digit);
    }
  }
  return digits;
}

/**
 * Builds the lookup key for a `(size, targetSum)` bucket.
 *
 * @param size - Cage cell count (`1..9`).
 * @param targetSum - Target sum (`1..45`).
 * @returns Numeric bucket key.
 */
function bucketKey(size: number, targetSum: number): number {
  return size * 100 + targetSum;
}

/**
 * Precomputes all valid 9-bit digit-combination masks grouped by `(size, targetSum)`
 * in exact lexicographical order of their ascending digit tuples.
 *
 * @returns Map from numeric `(size, targetSum)` key to ordered masks.
 */
function buildCombinationTable(): ReadonlyMap<number, readonly number[]> {
  const buckets = new Map<number, number[]>();

  const recurse = (startDigit: number, remaining: number, sum: number, mask: number): void => {
    if (remaining === 0) {
      const size = countBits(mask);
      const key = bucketKey(size, sum);
      const list = buckets.get(key);
      if (list !== undefined) {
        list.push(mask);
      } else {
        buckets.set(key, [mask]);
      }
      return;
    }

    const maxStart = MAX_DIGIT - remaining + 1;
    for (let digit = startDigit; digit <= maxStart; digit += 1) {
      recurse(digit + 1, remaining - 1, sum + digit, mask | (1 << (digit - 1)));
    }
  };

  for (let size = MIN_CAGE_SIZE; size <= MAX_CAGE_SIZE; size += 1) {
    recurse(MIN_DIGIT, size, 0, 0);
  }

  return buckets;
}

/**
 * Counts the number of set bits in a 9-bit integer mask.
 *
 * @param mask - Non-negative integer bitmask.
 * @returns Population count of `mask`.
 */
function countBits(mask: number): number {
  let value = mask;
  let count = 0;
  while (value > 0) {
    value &= value - 1;
    count += 1;
  }
  return count;
}

/** Precomputed table of all 511 non-empty Killer Sudoku digit combinations. */
const COMBINATION_MASK_TABLE: ReadonlyMap<number, readonly number[]> = buildCombinationTable();

/**
 * Returns lexicographically sorted arrays of distinct digits (`1..9`) that sum
 * to `targetSum` across `size` cells while respecting optional `include`/`exclude` filters.
 *
 * Maintains exact parity with `sudoku_engine.combinations.get_cage_combinations`:
 * out-of-range parameters throw `RangeError`, whereas mathematically unsatisfiable
 * combinations (such as impossible sums or overlapping `include`/`exclude` digits)
 * return an empty array.
 *
 * @param size - Number of cells in the cage (`1..9`).
 * @param targetSum - Target sum of distinct digits (`1..45`).
 * @param options - Optional required (`include`) and forbidden (`exclude`) digit filters.
 * @returns Lexicographically sorted array of ascending digit tuples.
 * @throws {RangeError} When `size`, `targetSum`, or any filter digit is out of range.
 */
export function getKillerCombinations(
  size: number,
  targetSum: number,
  options?: KillerCombinationOptions,
): readonly (readonly number[])[] {
  if (!Number.isInteger(size) || size < MIN_CAGE_SIZE || size > MAX_CAGE_SIZE) {
    throw new RangeError(`Cage size must be an integer between 1 and 9, got ${String(size)}.`);
  }
  if (!Number.isInteger(targetSum) || targetSum < MIN_TARGET_SUM || targetSum > MAX_TARGET_SUM) {
    throw new RangeError(
      `Target sum must be an integer between 1 and 45, got ${String(targetSum)}.`,
    );
  }

  const requiredMask =
    options?.include !== undefined ? digitsToMask(options.include, "include") : 0;
  const forbiddenMask =
    options?.exclude !== undefined ? digitsToMask(options.exclude, "exclude") : 0;

  if ((requiredMask & forbiddenMask) !== 0) {
    return [];
  }

  const baseMasks = COMBINATION_MASK_TABLE.get(bucketKey(size, targetSum));
  if (baseMasks === undefined || baseMasks.length === 0) {
    return [];
  }

  const results: (readonly number[])[] = [];
  for (const mask of baseMasks) {
    if ((mask & requiredMask) === requiredMask && (mask & forbiddenMask) === 0) {
      results.push(maskToDigits(mask));
    }
  }
  return results;
}

/**
 * Builds a canonical comma-separated key for a Killer digit combination
 * (for example, `[1, 2, 6]` -> `"1,2,6"`), suitable for scratchpad toggle tracking.
 *
 * @param digits - Digit combination to serialize.
 * @returns Canonical ascending comma-separated string key.
 */
export function combinationKey(digits: readonly number[]): string {
  return [...digits].sort((a, b) => a - b).join(",");
}
