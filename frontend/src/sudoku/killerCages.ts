/**
 * Pure Killer Sudoku cage geometry, border calculation, deterministic graph
 * coloring, and partition integrity utilities.
 */

import {
  BOARD_SIZE,
  CELL_COUNT,
  FULL_BOARD_SUM,
  type CageBorderFlags,
  type CageIntegritySummary,
  type CellCoord,
  type KillerCage,
} from "./types";

/** Minimum achievable sum of distinct digits (`1..9`) for each cage size `1..9`. */
export const MIN_CAGE_SUM: Readonly<Record<number, number>> = {
  1: 1,
  2: 3,
  3: 6,
  4: 10,
  5: 15,
  6: 21,
  7: 28,
  8: 36,
  9: 45,
};

/** Maximum achievable sum of distinct digits (`1..9`) for each cage size `1..9`. */
export const MAX_CAGE_SUM: Readonly<Record<number, number>> = {
  1: 9,
  2: 17,
  3: 24,
  4: 30,
  5: 35,
  6: 39,
  7: 42,
  8: 44,
  9: 45,
};

/** Four-directional orthogonal neighbor offsets `(dRow, dCol)`. */
const ORTHOGONAL_DELTAS: readonly (readonly [number, number])[] = [
  [-1, 0],
  [0, 1],
  [1, 0],
  [0, -1],
];

/**
 * Converts a zero-indexed `(row, col)` pair into a row-major flat index in `0..80`.
 *
 * @param row - Zero-indexed board row in `0..8`.
 * @param col - Zero-indexed board column in `0..8`.
 * @returns Flat row-major cell index in `0..80`.
 * @throws {RangeError} When `row` or `col` is not an integer in `0..8`.
 */
export function coordToIndex(row: number, col: number): number {
  if (!Number.isInteger(row) || row < 0 || row >= BOARD_SIZE) {
    throw new RangeError(`Cell row must be an integer in 0..8, got ${String(row)}.`);
  }
  if (!Number.isInteger(col) || col < 0 || col >= BOARD_SIZE) {
    throw new RangeError(`Cell col must be an integer in 0..8, got ${String(col)}.`);
  }
  return row * BOARD_SIZE + col;
}

/**
 * Converts a row-major flat index in `0..80` into a zero-indexed {@link CellCoord}.
 *
 * @param index - Flat cell index in `0..80`.
 * @returns Corresponding `{ row, col }` coordinate.
 * @throws {RangeError} When `index` is not an integer in `0..80`.
 */
export function indexToCoord(index: number): CellCoord {
  if (!Number.isInteger(index) || index < 0 || index >= CELL_COUNT) {
    throw new RangeError(`Cell index must be an integer in 0..80, got ${String(index)}.`);
  }
  return {
    row: Math.floor(index / BOARD_SIZE),
    col: index % BOARD_SIZE,
  };
}

/**
 * Checks whether a collection of flat cell indices forms a single
 * 4-neighbor (orthogonally) contiguous region using breadth-first search.
 *
 * @param indices - Flat cell indices in `0..80`.
 * @returns `true` if `indices` is non-empty, all valid, and orthogonally connected.
 */
export function areCellsContiguous(indices: readonly number[]): boolean {
  if (indices.length === 0) {
    return false;
  }

  const unique = new Set<number>();
  for (const idx of indices) {
    if (!Number.isInteger(idx) || idx < 0 || idx >= CELL_COUNT) {
      return false;
    }
    unique.add(idx);
  }

  const first = unique.values().next().value;
  if (first === undefined) {
    return false;
  }

  const visited = new Set<number>([first]);
  const queue: number[] = [first];
  let head = 0;

  while (head < queue.length) {
    const current = queue[head];
    head += 1;
    if (current === undefined) {
      continue;
    }

    const row = Math.floor(current / BOARD_SIZE);
    const col = current % BOARD_SIZE;

    for (const [dRow, dCol] of ORTHOGONAL_DELTAS) {
      const nextRow = row + dRow;
      const nextCol = col + dCol;
      if (nextRow < 0 || nextRow >= BOARD_SIZE || nextCol < 0 || nextCol >= BOARD_SIZE) {
        continue;
      }
      const neighbor = nextRow * BOARD_SIZE + nextCol;
      if (unique.has(neighbor) && !visited.has(neighbor)) {
        visited.add(neighbor);
        queue.push(neighbor);
      }
    }
  }

  return visited.size === unique.size;
}

/**
 * Finds the top-most, then left-most flat cell index in a Killer cage.
 *
 * Used to position the cage's sum label consistently in the upper-left cell.
 *
 * @param cage - Killer cage containing at least one cell.
 * @returns Minimum flat index in `0..80` among `cage.cells`.
 * @throws {RangeError} When `cage.cells` is empty.
 */
export function getCageTopLeftIndex(cage: KillerCage): number {
  if (cage.cells.length === 0) {
    throw new RangeError(`Cannot determine top-left cell for empty cage ${String(cage.id)}.`);
  }

  let best = CELL_COUNT;
  for (const cell of cage.cells) {
    const idx = coordToIndex(cell.row, cell.col);
    if (idx < best) {
      best = idx;
    }
  }
  return best;
}

/**
 * Computes per-cell dashed border flags for every cell assigned to a Killer cage.
 *
 * An edge flag (`top`, `right`, `bottom`, `left`) is `true` when the orthogonal
 * neighbor in that direction is either outside the board or belongs to a
 * different cage.
 *
 * @param cages - All Killer cages currently defined on the board.
 * @returns Map from flat cell index (`0..80`) to its {@link CageBorderFlags}.
 */
export function computeCageBorders(cages: readonly KillerCage[]): Map<number, CageBorderFlags> {
  const cellToCageId = new Map<number, number>();
  for (const cage of cages) {
    for (const cell of cage.cells) {
      cellToCageId.set(coordToIndex(cell.row, cell.col), cage.id);
    }
  }

  const borders = new Map<number, CageBorderFlags>();
  for (const cage of cages) {
    for (const cell of cage.cells) {
      const { row, col } = cell;
      const idx = coordToIndex(row, col);

      const top = row === 0 || cellToCageId.get(coordToIndex(row - 1, col)) !== cage.id;
      const right =
        col === BOARD_SIZE - 1 || cellToCageId.get(coordToIndex(row, col + 1)) !== cage.id;
      const bottom =
        row === BOARD_SIZE - 1 || cellToCageId.get(coordToIndex(row + 1, col)) !== cage.id;
      const left = col === 0 || cellToCageId.get(coordToIndex(row, col - 1)) !== cage.id;

      borders.set(idx, { top, right, bottom, left });
    }
  }

  return borders;
}

/**
 * Assigns deterministic colorblind-safe tint indices (`0..paletteSize - 1`) to
 * Killer cages so orthogonally adjacent cages receive distinct colors.
 *
 * Uses deterministic DSATUR (degree-of-saturation) greedy coloring over the cage
 * adjacency graph with a bounded backtracking refinement when needed, ensuring
 * adjacent planar cages are cleanly separated.
 *
 * @param cages - Killer cages to color.
 * @param paletteSize - Number of available tint slots. Defaults to `4`.
 * @returns Map from `cage.id` to a color index in `0..(paletteSize - 1)`.
 */
export function assignCageColorIndices(
  cages: readonly KillerCage[],
  paletteSize = 4,
): Map<number, number> {
  const result = new Map<number, number>();
  if (cages.length === 0) {
    return result;
  }

  const effectivePaletteSize =
    Number.isInteger(paletteSize) && paletteSize >= 1 ? paletteSize : 4;

  const cellToCageId = new Map<number, number>();
  const adjacency = new Map<number, Set<number>>();
  const topLeftById = new Map<number, number>();

  for (const cage of cages) {
    adjacency.set(cage.id, new Set<number>());
    topLeftById.set(cage.id, cage.cells.length > 0 ? getCageTopLeftIndex(cage) : CELL_COUNT);
    for (const cell of cage.cells) {
      cellToCageId.set(coordToIndex(cell.row, cell.col), cage.id);
    }
  }

  for (const cage of cages) {
    const neighbors = adjacency.get(cage.id);
    if (neighbors === undefined) {
      continue;
    }
    for (const cell of cage.cells) {
      for (const [dRow, dCol] of ORTHOGONAL_DELTAS) {
        const nextRow = cell.row + dRow;
        const nextCol = cell.col + dCol;
        if (nextRow < 0 || nextRow >= BOARD_SIZE || nextCol < 0 || nextCol >= BOARD_SIZE) {
          continue;
        }
        const neighborCageId = cellToCageId.get(coordToIndex(nextRow, nextCol));
        if (neighborCageId !== undefined && neighborCageId !== cage.id) {
          neighbors.add(neighborCageId);
        }
      }
    }
  }

  // Deterministic ordering by top-left cell index, then cage ID.
  const orderedIds = Array.from(adjacency.keys()).sort((a, b) => {
    const topA = topLeftById.get(a) ?? CELL_COUNT;
    const topB = topLeftById.get(b) ?? CELL_COUNT;
    if (topA !== topB) {
      return topA - topB;
    }
    return a - b;
  });

  // DSATUR greedy pass: pick the uncolored cage with highest neighbor-color saturation,
  // breaking ties by total degree, then top-left index, then cage ID.
  const uncolored = new Set<number>(orderedIds);
  let hasConflict = false;

  while (uncolored.size > 0) {
    let bestId: number | undefined;
    let bestSaturation = -1;
    let bestDegree = -1;
    let bestTopLeft = CELL_COUNT + 1;

    for (const cageId of orderedIds) {
      if (!uncolored.has(cageId)) {
        continue;
      }
      const neighbors = adjacency.get(cageId);
      const usedNeighborColors = new Set<number>();
      let degree = 0;
      if (neighbors !== undefined) {
        degree = neighbors.size;
        for (const neighborId of neighbors) {
          const neighborColor = result.get(neighborId);
          if (neighborColor !== undefined) {
            usedNeighborColors.add(neighborColor);
          }
        }
      }

      const saturation = usedNeighborColors.size;
      const topLeft = topLeftById.get(cageId) ?? CELL_COUNT;

      if (
        bestId === undefined ||
        saturation > bestSaturation ||
        (saturation === bestSaturation && degree > bestDegree) ||
        (saturation === bestSaturation && degree === bestDegree && topLeft < bestTopLeft) ||
        (saturation === bestSaturation &&
          degree === bestDegree &&
          topLeft === bestTopLeft &&
          cageId < bestId)
      ) {
        bestId = cageId;
        bestSaturation = saturation;
        bestDegree = degree;
        bestTopLeft = topLeft;
      }
    }

    if (bestId === undefined) {
      break;
    }

    const neighborColors = new Map<number, number>();
    const neighbors = adjacency.get(bestId);
    if (neighbors !== undefined) {
      for (const neighborId of neighbors) {
        const c = result.get(neighborId);
        if (c !== undefined) {
          neighborColors.set(c, (neighborColors.get(c) ?? 0) + 1);
        }
      }
    }

    let chosenColor: number | undefined;
    for (let color = 0; color < effectivePaletteSize; color += 1) {
      if (!neighborColors.has(color)) {
        chosenColor = color;
        break;
      }
    }

    if (chosenColor === undefined) {
      hasConflict = true;
      // Fallback: choose the color with fewest adjacent conflicts.
      let minCount = Number.POSITIVE_INFINITY;
      let fallbackColor = 0;
      for (let color = 0; color < effectivePaletteSize; color += 1) {
        const count = neighborColors.get(color) ?? 0;
        if (count < minCount) {
          minCount = count;
          fallbackColor = color;
        }
      }
      chosenColor = fallbackColor;
    }

    result.set(bestId, chosenColor);
    uncolored.delete(bestId);
  }

  // If DSATUR encountered a conflict (possible on adversarial planar graphs with 4 colors),
  // attempt a bounded exact backtracking coloring to guarantee conflict-free adjacency.
  if (hasConflict && effectivePaletteSize >= 2) {
    const exact = new Map<number, number>();
    let stepsRemaining = 50_000;

    const solveExact = (depth: number): boolean => {
      if (depth === orderedIds.length) {
        return true;
      }
      if (stepsRemaining <= 0) {
        return false;
      }
      stepsRemaining -= 1;

      // Pick uncolored vertex with fewest available colors (MRV).
      let candidateId: number | undefined;
      let candidateAvailable: number[] = [];
      let fewestAvailable = effectivePaletteSize + 1;

      for (const cageId of orderedIds) {
        if (exact.has(cageId)) {
          continue;
        }
        const neighbors = adjacency.get(cageId);
        const blocked = new Set<number>();
        if (neighbors !== undefined) {
          for (const neighborId of neighbors) {
            const c = exact.get(neighborId);
            if (c !== undefined) {
              blocked.add(c);
            }
          }
        }
        const available: number[] = [];
        for (let color = 0; color < effectivePaletteSize; color += 1) {
          if (!blocked.has(color)) {
            available.push(color);
          }
        }
        if (available.length === 0) {
          return false;
        }
        if (available.length < fewestAvailable) {
          fewestAvailable = available.length;
          candidateId = cageId;
          candidateAvailable = available;
          if (fewestAvailable === 1) {
            break;
          }
        }
      }

      if (candidateId === undefined) {
        return true;
      }

      for (const color of candidateAvailable) {
        exact.set(candidateId, color);
        if (solveExact(depth + 1)) {
          return true;
        }
        exact.delete(candidateId);
      }

      return false;
    };

    if (solveExact(0)) {
      return exact;
    }
  }

  return result;
}

/**
 * Evaluates coverage, sum-to-405 integrity, and duplicate-digit violations
 * across all defined Killer cages.
 *
 * @param cages - All Killer cages defined on the board.
 * @param values - Flat 81-element array of board digits (`0` for empty, `1..9` for filled).
 * @returns {@link CageIntegritySummary} describing current Killer cage validity.
 */
export function computeCageIntegrity(
  cages: readonly KillerCage[],
  values: readonly number[],
): CageIntegritySummary {
  const coveredCells = new Set<number>();
  let totalCellEntries = 0;
  let totalSum = 0;
  const duplicateCageIds: number[] = [];

  for (const cage of cages) {
    totalSum += cage.targetSum;
    const seenDigits = new Set<number>();
    let hasDuplicate = false;

    for (const cell of cage.cells) {
      const idx = coordToIndex(cell.row, cell.col);
      coveredCells.add(idx);
      totalCellEntries += 1;

      const digit = values[idx] ?? 0;
      if (digit >= 1 && digit <= BOARD_SIZE) {
        if (seenDigits.has(digit)) {
          hasDuplicate = true;
        } else {
          seenDigits.add(digit);
        }
      }
    }

    if (hasDuplicate) {
      duplicateCageIds.push(cage.id);
    }
  }

  duplicateCageIds.sort((a, b) => a - b);

  return {
    cellsAssigned: coveredCells.size,
    totalSum,
    isFullCoverage: coveredCells.size === CELL_COUNT && totalCellEntries === CELL_COUNT,
    isSum405: totalSum === FULL_BOARD_SUM,
    duplicateCageIds,
  };
}
