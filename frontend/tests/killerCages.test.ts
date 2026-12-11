/**
 * Vitest unit tests for Killer Sudoku cage geometry, borders, deterministic
 * graph coloring, and partition integrity (`src/sudoku/killerCages.ts`).
 */

import { describe, expect, it } from "vitest";
import {
  areCellsContiguous,
  assignCageColorIndices,
  computeCageBorders,
  computeCageIntegrity,
  coordToIndex,
  getCageTopLeftIndex,
  indexToCoord,
  MAX_CAGE_SUM,
  MIN_CAGE_SUM,
} from "../src/sudoku/killerCages";
import type { KillerCage } from "../src/sudoku/types";

/**
 * Helper to construct a {@link KillerCage} from `[row, col]` coordinate tuples.
 *
 * @param id - Unique cage ID.
 * @param coords - Coordinate pairs belonging to the cage.
 * @param targetSum - Target sum of distinct digits in the cage.
 * @returns Immutable {@link KillerCage}.
 */
function makeCage(
  id: number,
  coords: readonly (readonly [number, number])[],
  targetSum: number,
): KillerCage {
  return {
    id,
    cells: coords.map(([row, col]) => ({ row, col })),
    targetSum,
  };
}

/**
 * Builds a full 81-cell Killer cage partition composed of 27 horizontal
 * 3-cell cages summing to 405 (`27 * 15 = 405`).
 *
 * @returns Array of 27 non-overlapping contiguous {@link KillerCage} items.
 */
function buildFullPartitionCages(): KillerCage[] {
  const cages: KillerCage[] = [];
  let id = 1;
  for (let row = 0; row < 9; row += 1) {
    for (let block = 0; block < 3; block += 1) {
      const startCol = block * 3;
      cages.push(
        makeCage(
          id++,
          [
            [row, startCol],
            [row, startCol + 1],
            [row, startCol + 2],
          ],
          15,
        ),
      );
    }
  }
  return cages;
}

describe("killerCages utilities", () => {
  it("exposes exact MIN_CAGE_SUM and MAX_CAGE_SUM bounds for sizes 1..9", () => {
    expect(MIN_CAGE_SUM[1]).toBe(1);
    expect(MAX_CAGE_SUM[1]).toBe(9);
    expect(MIN_CAGE_SUM[2]).toBe(3);
    expect(MAX_CAGE_SUM[2]).toBe(17);
    expect(MIN_CAGE_SUM[3]).toBe(6);
    expect(MAX_CAGE_SUM[3]).toBe(24);
    expect(MIN_CAGE_SUM[9]).toBe(45);
    expect(MAX_CAGE_SUM[9]).toBe(45);
  });

  it("converts coordinates and flat indices accurately and rejects out-of-range inputs", () => {
    expect(coordToIndex(0, 0)).toBe(0);
    expect(coordToIndex(4, 5)).toBe(41);
    expect(coordToIndex(8, 8)).toBe(80);
    expect(indexToCoord(41)).toEqual({ row: 4, col: 5 });

    expect(() => coordToIndex(-1, 0)).toThrow(RangeError);
    expect(() => coordToIndex(0, 9)).toThrow(RangeError);
    expect(() => indexToCoord(-1)).toThrow(RangeError);
    expect(() => indexToCoord(81)).toThrow(RangeError);
  });

  it("validates 4-neighbor orthogonal contiguity via BFS", () => {
    expect(areCellsContiguous([])).toBe(false);
    expect(areCellsContiguous([0])).toBe(true);
    // L-shape: (0,0), (1,0), (1,1)
    expect(areCellsContiguous([0, 9, 10])).toBe(true);
    // Diagonal-only cells (0,0) and (1,1) are NOT orthogonally contiguous
    expect(areCellsContiguous([0, 10])).toBe(false);
    // Disconnected horizontal pair (0,0) and (0,2)
    expect(areCellsContiguous([0, 2])).toBe(false);
    // Out-of-range index rejected
    expect(areCellsContiguous([0, 81])).toBe(false);
  });

  it("finds the top-most then left-most cell index of a cage", () => {
    const lCage = makeCage(
      1,
      [
        [2, 3],
        [1, 4],
        [1, 3],
      ],
      14,
    );
    expect(getCageTopLeftIndex(lCage)).toBe(coordToIndex(1, 3));
    expect(() => getCageTopLeftIndex(makeCage(2, [], 5))).toThrow(RangeError);
  });

  it("computes exact dashed cage borders for shared and exterior edges", () => {
    const cages = [
      makeCage(
        1,
        [
          [0, 0],
          [0, 1],
          [1, 1],
        ],
        12,
      ),
      makeCage(2, [[1, 0]], 4),
    ];

    const borders = computeCageBorders(cages);
    // (0,0) connects right to (0,1), exterior on top/bottom/left
    expect(borders.get(coordToIndex(0, 0))).toEqual({
      top: true,
      right: false,
      bottom: true,
      left: true,
    });
    // (0,1) connects left to (0,0) and bottom to (1,1)
    expect(borders.get(coordToIndex(0, 1))).toEqual({
      top: true,
      right: true,
      bottom: false,
      left: false,
    });
    // (1,0) is a 1-cell cage surrounded on all 4 sides
    expect(borders.get(coordToIndex(1, 0))).toEqual({
      top: true,
      right: true,
      bottom: true,
      left: true,
    });
  });

  it("deterministically 4-colors cages so no two orthogonally adjacent cages share a tint", () => {
    const cages = buildFullPartitionCages();
    const colorsFirst = assignCageColorIndices(cages, 4);
    const colorsSecond = assignCageColorIndices(cages, 4);

    // Deterministic across repeated runs
    expect(Array.from(colorsFirst.entries())).toEqual(Array.from(colorsSecond.entries()));
    expect(colorsFirst.size).toBe(cages.length);

    // Every color is within 0..3
    for (const color of colorsFirst.values()) {
      expect(color).toBeGreaterThanOrEqual(0);
      expect(color).toBeLessThan(4);
    }

    // Verify zero orthogonally adjacent cages share a color
    const cellToCageId = new Map<number, number>();
    for (const cage of cages) {
      for (const cell of cage.cells) {
        cellToCageId.set(coordToIndex(cell.row, cell.col), cage.id);
      }
    }

    const deltas: readonly (readonly [number, number])[] = [
      [-1, 0],
      [1, 0],
      [0, -1],
      [0, 1],
    ];
    for (const cage of cages) {
      const myColor = colorsFirst.get(cage.id);
      for (const cell of cage.cells) {
        for (const [dr, dc] of deltas) {
          const nr = cell.row + dr;
          const nc = cell.col + dc;
          if (nr < 0 || nr >= 9 || nc < 0 || nc >= 9) {
            continue;
          }
          const neighborCageId = cellToCageId.get(coordToIndex(nr, nc));
          if (neighborCageId !== undefined && neighborCageId !== cage.id) {
            expect(colorsFirst.get(neighborCageId)).not.toBe(myColor);
          }
        }
      }
    }
  });

  it("computes cage coverage, 405-sum integrity, and duplicate-digit cage IDs", () => {
    const fullCages = buildFullPartitionCages();
    const values = Array.from({ length: 81 }, () => 0);

    const cleanSummary = computeCageIntegrity(fullCages, values);
    expect(cleanSummary).toEqual({
      cellsAssigned: 81,
      totalSum: 405,
      isFullCoverage: true,
      isSum405: true,
      duplicateCageIds: [],
    });

    // Introduce duplicate digit 5 inside cage 1 ([0,0] and [0,2])
    values[coordToIndex(0, 0)] = 5;
    values[coordToIndex(0, 2)] = 5;

    const dupSummary = computeCageIntegrity(fullCages, values);
    expect(dupSummary.duplicateCageIds).toEqual([1]);

    // Partial coverage check
    const partialSummary = computeCageIntegrity(fullCages.slice(0, 2), values);
    expect(partialSummary.cellsAssigned).toBe(6);
    expect(partialSummary.totalSum).toBe(30);
    expect(partialSummary.isFullCoverage).toBe(false);
    expect(partialSummary.isSum405).toBe(false);
  });
});
