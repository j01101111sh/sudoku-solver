/**
 * Vitest unit tests for Killer Sudoku cage combination math (`src/sudoku/combinations.ts`),
 * verifying exact parity with `sudoku_engine.combinations.get_cage_combinations`.
 */

import { describe, expect, it } from "vitest";
import { combinationKey, getKillerCombinations } from "../src/sudoku/combinations";

describe("Killer Sudoku combinations math", () => {
  it("matches Python sudoku_engine.combinations for size=3, sum=15, exclude=[9]", () => {
    const combos = getKillerCombinations(3, 15, { exclude: [9] });
    expect(combos).toEqual([
      [1, 6, 8],
      [2, 5, 8],
      [2, 6, 7],
      [3, 4, 8],
      [3, 5, 7],
      [4, 5, 6],
    ]);
  });

  it("returns exact unique combinations for classic Killer anchor sums", () => {
    expect(getKillerCombinations(1, 7)).toEqual([[7]]);
    expect(getKillerCombinations(2, 3)).toEqual([[1, 2]]);
    expect(getKillerCombinations(2, 17)).toEqual([[8, 9]]);
    expect(getKillerCombinations(3, 6)).toEqual([[1, 2, 3]]);
    expect(getKillerCombinations(3, 24)).toEqual([[7, 8, 9]]);
    expect(getKillerCombinations(9, 45)).toEqual([[1, 2, 3, 4, 5, 6, 7, 8, 9]]);
  });

  it("supports combined include and exclude filters", () => {
    const combos = getKillerCombinations(3, 15, { include: [2], exclude: [9] });
    expect(combos).toEqual([
      [2, 5, 8],
      [2, 6, 7],
    ]);
  });

  it("returns an empty array for unsatisfiable sums or overlapping include/exclude sets", () => {
    expect(getKillerCombinations(2, 18)).toEqual([]);
    expect(getKillerCombinations(3, 5)).toEqual([]);
    expect(getKillerCombinations(3, 15, { include: [5], exclude: [5] })).toEqual([]);
  });

  it("throws RangeError on out-of-range size, targetSum, or filter digits", () => {
    expect(() => getKillerCombinations(0, 5)).toThrow(RangeError);
    expect(() => getKillerCombinations(10, 45)).toThrow(RangeError);
    expect(() => getKillerCombinations(2, 0)).toThrow(RangeError);
    expect(() => getKillerCombinations(2, 46)).toThrow(RangeError);
    expect(() => getKillerCombinations(2, 10, { include: [0] })).toThrow(RangeError);
    expect(() => getKillerCombinations(2, 10, { exclude: [10] })).toThrow(RangeError);
  });

  it("builds canonical ascending combination keys for scratchpad toggle tracking", () => {
    expect(combinationKey([1, 2, 6])).toBe("1,2,6");
    expect(combinationKey([6, 1, 2])).toBe("1,2,6");
    expect(combinationKey([9])).toBe("9");
  });
});
