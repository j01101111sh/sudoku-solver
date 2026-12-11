/**
 * Deterministic step-by-step walkthrough state reconstruction for the
 * human-logic hint scrubber.
 *
 * Replaying placements from `0..stepIndex` guarantees exact forward and
 * backward scrubbing without drift or mutable side effects.
 */

import { coordToIndex } from "./killerCages";
import { BOARD_SIZE, CELL_COUNT, type SolveStepPayload } from "./types";

/** Reconstructed board snapshot at a specific walkthrough step index. */
export interface WalkthroughSnapshot {
  /** Clamped active step index (`-1` when before step 0 or when `steps` is empty). */
  readonly stepIndex: number;
  /** Flat 81-element board digit array after applying steps `0..stepIndex`. */
  readonly values: readonly number[];
  /** Flat indices of cells visually highlighted as supporting context for `activeStep`. */
  readonly highlightCells: ReadonlySet<number>;
  /** Flat indices of cells receiving placements or eliminations in `activeStep`. */
  readonly targetCells: ReadonlySet<number>;
  /** Map from flat cell index to sorted unique candidate digits eliminated in `activeStep`. */
  readonly eliminatedByCell: ReadonlyMap<number, readonly number[]>;
  /** The active {@link SolveStepPayload}, or `null` when `stepIndex < 0`. */
  readonly activeStep: SolveStepPayload | null;
}

/**
 * Parses an 81-character grid string (`0`-`9` or `.`) into a mutable 81-number array.
 *
 * @param grid81 - Puzzle grid string; whitespace is stripped before parsing.
 * @returns Mutable 81-element array of digits in `0..9`.
 * @throws {RangeError} When the stripped string does not have length 81 or has invalid characters.
 */
function parseGrid81(grid81: string): number[] {
  const cleaned = grid81.replace(/\s+/g, "");
  if (cleaned.length !== CELL_COUNT) {
    throw new RangeError(
      `Initial grid string must contain exactly 81 cells, got ${String(cleaned.length)}.`,
    );
  }

  const values: number[] = [];
  for (let i = 0; i < CELL_COUNT; i += 1) {
    const ch = cleaned.charAt(i);
    if (ch === "." || ch === "0") {
      values.push(0);
    } else if (ch >= "1" && ch <= "9") {
      values.push(Number(ch));
    } else {
      throw new RangeError(`Initial grid string contains invalid character "${ch}" at index ${String(i)}.`);
    }
  }
  return values;
}

/**
 * Deterministically reconstructs the board state and visual annotations at
 * `stepIndex` by replaying `steps[0..stepIndex]` from `initialGrid81`.
 *
 * - Passing `stepIndex < 0` (or an empty `steps` array) returns the initial board
 *   with `stepIndex: -1`, empty highlight/elimination sets, and `activeStep: null`.
 * - Passing `stepIndex >= steps.length` clamps to `steps.length - 1`.
 *
 * @param initialGrid81 - Starting 81-character puzzle grid string (`0`-`9` or `.`).
 * @param steps - Ordered sequence of logical deduction steps from `/hints/`.
 * @param stepIndex - Desired zero-based step index to inspect (or `-1` for initial state).
 * @returns Immutable {@link WalkthroughSnapshot} for the requested step.
 * @throws {RangeError} When `initialGrid81` is malformed.
 */
export function reconstructWalkthroughStep(
  initialGrid81: string,
  steps: readonly SolveStepPayload[],
  stepIndex: number,
): WalkthroughSnapshot {
  const values = parseGrid81(initialGrid81);

  if (steps.length === 0 || stepIndex < 0) {
    return {
      stepIndex: -1,
      values,
      highlightCells: new Set<number>(),
      targetCells: new Set<number>(),
      eliminatedByCell: new Map<number, readonly number[]>(),
      activeStep: null,
    };
  }

  const clampedIndex = Math.min(Math.floor(stepIndex), steps.length - 1);

  for (let i = 0; i <= clampedIndex; i += 1) {
    const step = steps[i];
    if (step === undefined) {
      continue;
    }
    for (const placement of step.placements) {
      if (
        Number.isInteger(placement.digit) &&
        placement.digit >= 1 &&
        placement.digit <= BOARD_SIZE
      ) {
        const idx = coordToIndex(placement.row, placement.col);
        values[idx] = placement.digit;
      }
    }
  }

  const activeStep = steps[clampedIndex] ?? null;
  const highlightCells = new Set<number>();
  const targetCells = new Set<number>();
  const eliminatedSets = new Map<number, Set<number>>();

  if (activeStep !== null) {
    for (const [row, col] of activeStep.highlight_cells) {
      highlightCells.add(coordToIndex(row, col));
    }

    for (const placement of activeStep.placements) {
      targetCells.add(coordToIndex(placement.row, placement.col));
    }

    for (const elimination of activeStep.eliminations) {
      const idx = coordToIndex(elimination.row, elimination.col);
      targetCells.add(idx);

      let digitsSet = eliminatedSets.get(idx);
      if (digitsSet === undefined) {
        digitsSet = new Set<number>();
        eliminatedSets.set(idx, digitsSet);
      }
      for (const digit of elimination.digits) {
        if (Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE) {
          digitsSet.add(digit);
        }
      }
    }
  }

  const eliminatedByCell = new Map<number, readonly number[]>();
  for (const [cellIndex, digitsSet] of eliminatedSets.entries()) {
    eliminatedByCell.set(
      cellIndex,
      Array.from(digitsSet).sort((a, b) => a - b),
    );
  }

  return {
    stepIndex: clampedIndex,
    values,
    highlightCells,
    targetCells,
    eliminatedByCell,
    activeStep,
  };
}
