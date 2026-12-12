/**
 * Vitest unit tests for `BoardStore` (`src/sudoku/boardStore.ts`) and
 * deterministic walkthrough reconstruction (`src/sudoku/walkthroughState.ts`).
 */

import { describe, expect, it, vi } from "vitest";
import { BoardStore } from "../src/sudoku/boardStore";
import { coordToIndex } from "../src/sudoku/killerCages";
import type { PresetPuzzle, SolveStepPayload } from "../src/sudoku/types";
import { reconstructWalkthroughStep } from "../src/sudoku/walkthroughState";

/**
 * Builds a minimal Classic Sudoku preset puzzle for unit testing.
 *
 * @returns Classic {@link PresetPuzzle} with a few top-row givens.
 */
function createClassicPreset(): PresetPuzzle {
  return {
    id: "classic-test",
    name: "Classic Test",
    variant: "classic",
    difficulty: "easy",
    grid: `530070000${"0".repeat(72)}`,
    cages: [],
  };
}

/**
 * Builds a minimal Killer Sudoku preset puzzle for unit testing.
 *
 * @returns Killer {@link PresetPuzzle} with two adjacent cages.
 */
function createKillerPreset(): PresetPuzzle {
  return {
    id: "killer-test",
    name: "Killer Test",
    variant: "killer",
    difficulty: "medium",
    grid: "0".repeat(81),
    cages: [
      {
        cells: [
          [0, 0],
          [0, 1],
        ],
        target_sum: 9,
      },
      {
        cells: [
          [0, 2],
          [1, 2],
        ],
        target_sum: 11,
      },
    ],
  };
}

/**
 * Builds a two-step solve walkthrough fixture for testing forward and backward scrubbing.
 *
 * @returns Array of two {@link SolveStepPayload} items.
 */
function createWalkthroughSteps(): SolveStepPayload[] {
  return [
    {
      technique: "naked_single",
      difficulty_weight: 1,
      placements: [{ row: 0, col: 2, digit: 4 }],
      eliminations: [],
      highlight_cells: [
        [0, 0],
        [0, 1],
      ],
      highlight_cages: [],
      explanation: "R1C3 can only be 4.",
    },
    {
      technique: "pointing_pair",
      difficulty_weight: 3,
      placements: [{ row: 1, col: 0, digit: 6 }],
      eliminations: [{ row: 0, col: 3, digits: [6, 2] }],
      highlight_cells: [[1, 0]],
      highlight_cages: [0],
      explanation: "Eliminate 2 and 6 from R1C4 and place 6 at R2C1.",
    },
  ];
}

describe("BoardStore", () => {
  it("supports single selection, additive multi-select, range select, and clamped focus movement", () => {
    const store = new BoardStore();
    expect(store.activeCell).toBe(0);
    expect(Array.from(store.selectedCells)).toEqual([0]);

    // Clamped at top-left edge
    store.moveFocus(-1, -1);
    expect(store.activeCell).toBe(0);

    // Move right and down
    store.moveFocus(0, 1);
    expect(store.activeCell).toBe(1);
    expect(Array.from(store.selectedCells)).toEqual([1]);

    // Extend selection downward
    store.moveFocus(1, 0, true);
    expect(store.activeCell).toBe(10);
    expect(Array.from(store.selectedCells).sort((a, b) => a - b)).toEqual([1, 10]);

    // Additive click
    store.selectCell(11, true);
    expect(store.activeCell).toBe(11);
    expect(Array.from(store.selectedCells).sort((a, b) => a - b)).toEqual([1, 10, 11]);

    // Range selection
    store.selectRange([80, 79, 999, -1]);
    expect(Array.from(store.selectedCells).sort((a, b) => a - b)).toEqual([79, 80]);
    expect(store.activeCell).toBe(79);

    // Clamped at bottom-right edge
    store.selectCell(80);
    store.moveFocus(1, 1);
    expect(store.activeCell).toBe(80);
  });

  it("handles digit entry, corner/center pencil marks, and clearing across multi-selected cells", () => {
    const store = new BoardStore();
    store.selectRange([0, 1]);

    // Corner pencil marks
    expect(store.togglePencilMode()).toBe("corner");
    store.enterDigit(4);
    store.enterDigit(7);
    expect(Array.from(store.cornerNotes[0] ?? [])).toEqual([4, 7]);
    expect(Array.from(store.cornerNotes[1] ?? [])).toEqual([4, 7]);

    // Toggling an existing digit present in all selected cells removes it from all
    store.enterDigit(4);
    expect(Array.from(store.cornerNotes[0] ?? [])).toEqual([7]);
    expect(Array.from(store.cornerNotes[1] ?? [])).toEqual([7]);

    // Center pencil marks
    expect(store.togglePencilMode()).toBe("center");
    store.enterDigit(2);
    expect(Array.from(store.centerNotes[0] ?? [])).toEqual([2]);
    expect(Array.from(store.centerNotes[1] ?? [])).toEqual([2]);

    // Explicit toggle back to none
    expect(store.togglePencilMode("center")).toBe("none");

    // Entering a digit in value mode populates cells and clears pencil marks
    store.enterDigit(9);
    expect(store.values[0]).toBe(9);
    expect(store.values[1]).toBe(9);
    expect(store.origins[0]).toBe("user");
    expect(store.cornerNotes[0]?.size).toBe(0);
    expect(store.centerNotes[0]?.size).toBe(0);

    // Clear selected cells
    store.clearSelected();
    expect(store.values[0]).toBe(0);
    expect(store.origins[0]).toBe("empty");
  });

  it("supports full undo and redo history and protects locked given cells", () => {
    const store = new BoardStore();
    store.loadPreset(createClassicPreset());

    // Cell 0 is a locked given (5); attempting to overwrite or clear is a no-op
    store.selectCell(0);
    store.enterDigit(9);
    expect(store.values[0]).toBe(5);
    expect(store.origins[0]).toBe("given");
    store.clearSelected();
    expect(store.values[0]).toBe(5);

    // Edit empty cell 2
    store.selectCell(2);
    store.enterDigit(4);
    expect(store.values[2]).toBe(4);
    expect(store.canUndo).toBe(true);
    expect(store.canRedo).toBe(false);

    // Undo restores empty cell
    expect(store.undo()).toBe(true);
    expect(store.values[2]).toBe(0);
    expect(store.canRedo).toBe(true);

    // Redo re-applies digit 4
    expect(store.redo()).toBe(true);
    expect(store.values[2]).toBe(4);
    expect(store.canRedo).toBe(false);

    // New mutation clears redo stack
    store.undo();
    expect(store.canRedo).toBe(true);
    store.enterDigit(8);
    expect(store.canRedo).toBe(false);
    expect(store.values[2]).toBe(8);
  });

  it("applies solution strings marking newly filled cells as solved while keeping givens", () => {
    const store = new BoardStore();
    store.loadPreset(createClassicPreset());

    store.selectCell(2);
    store.enterDigit(4);

    const solved =
      "534678912672195348198342567859761423426853791713924856961537284287419635345286179";
    store.applySolution(solved);

    expect(store.values[0]).toBe(5);
    expect(store.origins[0]).toBe("given");
    expect(store.values[2]).toBe(4);
    expect(store.origins[2]).toBe("user");
    expect(store.values[3]).toBe(6);
    expect(store.origins[3]).toBe("solved");
    expect(store.values[80]).toBe(9);
    expect(store.origins[80]).toBe("solved");
  });

  it("detects Classic row, column, and box duplicate digit conflicts", () => {
    const store = new BoardStore();

    // Row conflict: (0,0) and (0,5)
    store.selectCell(coordToIndex(0, 0));
    store.enterDigit(7);
    store.selectCell(coordToIndex(0, 5));
    store.enterDigit(7);

    // Column conflict: (0,0) and (6,0)
    store.selectCell(coordToIndex(6, 0));
    store.enterDigit(7);

    // Box conflict: (1,1) shares box 0 with (0,0)
    store.selectCell(coordToIndex(1, 1));
    store.enterDigit(7);

    // Non-conflicting cell
    store.selectCell(coordToIndex(4, 4));
    store.enterDigit(3);

    const conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(0, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(0, 5))).toBe(true);
    expect(conflicts.has(coordToIndex(6, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(1, 1))).toBe(true);
    expect(conflicts.has(coordToIndex(4, 4))).toBe(false);
  });

  it("detects Killer duplicate-in-cage and exceeded/mismatched cage sum conflicts", () => {
    const store = new BoardStore();
    store.setVariant("killer");

    // L-shaped 3-cell cage at (0,0), (0,1), (1,1) with target sum 10
    store.selectRange([coordToIndex(0, 0), coordToIndex(0, 1), coordToIndex(1, 1)]);
    const created = store.createCageFromSelection(10);
    expect(created.ok).toBe(true);

    // Put 6 and 5 in (0,0) and (1,1) -> sum 11 > 10 (exceeded sum)
    store.selectCell(coordToIndex(0, 0));
    store.enterDigit(6);
    store.selectCell(coordToIndex(1, 1));
    store.enterDigit(5);

    let conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(0, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(1, 1))).toBe(true);

    // Fix to valid partial sum: 4 at (0,0), 5 at (1,1) -> sum 9 <= 10
    store.selectCell(coordToIndex(0, 0));
    store.enterDigit(4);
    conflicts = store.getConflictCells();
    expect(conflicts.size).toBe(0);

    // Duplicate digit inside cage (outside same row/col/box via 2-box L-cage)
    store.selectRange([coordToIndex(0, 2), coordToIndex(0, 3), coordToIndex(1, 3)]);
    const crossBoxCage = store.createCageFromSelection(15);
    expect(crossBoxCage.ok).toBe(true);

    // (0,2) and (1,3) are in different rows, columns, and 3x3 boxes, but same cage!
    store.selectCell(coordToIndex(0, 2));
    store.enterDigit(5);
    store.selectCell(coordToIndex(1, 3));
    store.enterDigit(5);

    conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(0, 2))).toBe(true);
    expect(conflicts.has(coordToIndex(1, 3))).toBe(true);
  });

  it("validates contiguous cages, splits overlapping cages, deletes cages, and auto-fills remaining 1-cell cages", () => {
    const store = new BoardStore();
    store.setVariant("killer");

    // Non-contiguous selection rejected
    store.selectRange([0, 2]);
    const nonContiguous = store.createCageFromSelection(10);
    expect(nonContiguous.ok).toBe(false);

    // Invalid target sum rejected
    store.selectRange([0, 1]);
    const invalidSum = store.createCageFromSelection(2);
    expect(invalidSum.ok).toBe(false);

    // Create 3-cell horizontal cage [0, 1, 2] with sum 15
    store.selectRange([0, 1, 2]);
    const threeCell = store.createCageFromSelection(15);
    expect(threeCell.ok).toBe(true);
    expect(store.cages).toHaveLength(1);

    // Split by selecting middle cell [1] -> original cage splits into [0] and [2]
    store.selectRange([1]);
    const middle = store.createCageFromSelection(5);
    expect(middle.ok).toBe(true);
    expect(store.cages).toHaveLength(3);
    expect(store.getCageAt(0)?.cells).toHaveLength(1);
    expect(store.getCageAt(1)?.targetSum).toBe(5);
    expect(store.getCageAt(2)?.cells).toHaveLength(1);

    // Delete cage at cell 1
    expect(store.deleteCageAt(1)).toBe(true);
    expect(store.getCageAt(1)).toBeNull();
    expect(store.deleteCageAt(1)).toBe(false);

    // Auto-fill remaining 79 single-cell cages
    const addedCount = store.autoFillRemainingSingleCages();
    expect(addedCount).toBe(79);
    const integrity = store.getCageIntegrity();
    expect(integrity.cellsAssigned).toBe(81);
    expect(integrity.isFullCoverage).toBe(true);

    // Clear all cages
    store.clearCages();
    expect(store.cages).toHaveLength(0);
  });

  it("serializes exact Django JSON payloads and notifies subscribers", () => {
    const store = new BoardStore();
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);

    store.loadPreset(createKillerPreset());
    expect(listener).toHaveBeenCalledTimes(1);

    store.selectCell(0);
    store.enterDigit(4);

    const killerPayload = store.toPayload();
    expect(killerPayload).toEqual({
      variant: "killer",
      grid: `4${"0".repeat(80)}`,
      cages: [
        {
          cells: [
            [0, 0],
            [0, 1],
          ],
          target_sum: 9,
        },
        {
          cells: [
            [0, 2],
            [1, 2],
          ],
          target_sum: 11,
        },
      ],
    });

    store.setVariant("classic");
    const classicPayload = store.toPayload();
    expect(classicPayload).toEqual({
      variant: "classic",
      grid: `4${"0".repeat(80)}`,
      cages: [],
    });

    const callsBeforeUnsubscribe = listener.mock.calls.length;
    unsubscribe();
    store.clearBoard();
    expect(listener).toHaveBeenCalledTimes(callsBeforeUnsubscribe);
  });

  it("detects Diagonal, Anti-Knight, and Anti-King conflicts individually and combined with Killer cages", () => {
    const store = new BoardStore();

    // Diagonal: main diagonal (0,0) and (4,4), anti-diagonal (0,8) and (3,5)
    store.selectCell(coordToIndex(0, 0));
    store.enterDigit(5);
    store.selectCell(coordToIndex(4, 4));
    store.enterDigit(5);
    store.selectCell(coordToIndex(0, 8));
    store.enterDigit(8);
    store.selectCell(coordToIndex(3, 5));
    store.enterDigit(8);

    // Without diagonal modifier, none of these share a row, col, or box
    expect(store.getConflictCells().size).toBe(0);

    store.toggleModifier("diagonal", true);
    let conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(0, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(4, 4))).toBe(true);
    expect(conflicts.has(coordToIndex(0, 8))).toBe(true);
    expect(conflicts.has(coordToIndex(3, 5))).toBe(true);

    // Anti-Knight: (1,0) and (2,2) are (+1, +2) apart — different row, col, box? Same box 0!
    // Use (1,1) and (3,2) -> (+2, +1), different row, col, and 3x3 box!
    store.toggleModifier("diagonal", false);
    store.clearBoard();
    store.selectCell(coordToIndex(1, 1));
    store.enterDigit(6);
    store.selectCell(coordToIndex(3, 2));
    store.enterDigit(6);
    expect(store.getConflictCells().size).toBe(0);

    store.toggleModifier("anti_knight", true);
    conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(1, 1))).toBe(true);
    expect(conflicts.has(coordToIndex(3, 2))).toBe(true);

    // Anti-King: (2,2) and (3,3) are diagonally adjacent across box boundary (different row, col, box)
    store.toggleModifier("anti_knight", false);
    store.clearBoard();
    store.selectCell(coordToIndex(2, 2));
    store.enterDigit(9);
    store.selectCell(coordToIndex(3, 3));
    store.enterDigit(9);
    expect(store.getConflictCells().size).toBe(0);

    store.toggleModifier("anti_king", true);
    conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(2, 2))).toBe(true);
    expect(conflicts.has(coordToIndex(3, 3))).toBe(true);

    // Combine Killer cages with Diagonal + Anti-Knight + Anti-King simultaneously
    store.clearBoard();
    store.setVariant("killer");
    store.setModifiers(["diagonal", "anti_knight", "anti_king"]);

    // Killer cage at (6,0), (6,1) with target sum 5 -> put 4 and 3 (exceeds sum -> conflict)
    store.selectRange([coordToIndex(6, 0), coordToIndex(6, 1)]);
    const cageResult = store.createCageFromSelection(5);
    expect(cageResult.ok).toBe(true);
    store.selectCell(coordToIndex(6, 0));
    store.enterDigit(4);
    store.selectCell(coordToIndex(6, 1));
    store.enterDigit(3);

    // Diagonal conflict at (0,0) and (8,8)
    store.selectCell(coordToIndex(0, 0));
    store.enterDigit(2);
    store.selectCell(coordToIndex(8, 8));
    store.enterDigit(2);

    // Anti-knight conflict at (1,4) and (3,5)
    store.selectCell(coordToIndex(1, 4));
    store.enterDigit(7);
    store.selectCell(coordToIndex(3, 5));
    store.enterDigit(7);

    conflicts = store.getConflictCells();
    expect(conflicts.has(coordToIndex(6, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(6, 1))).toBe(true);
    expect(conflicts.has(coordToIndex(0, 0))).toBe(true);
    expect(conflicts.has(coordToIndex(8, 8))).toBe(true);
    expect(conflicts.has(coordToIndex(1, 4))).toBe(true);
    expect(conflicts.has(coordToIndex(3, 5))).toBe(true);
  });

  it("serializes modifiers in toPayload() only when active and supports undo/redo", () => {
    const store = new BoardStore();
    expect("modifiers" in store.toPayload()).toBe(false);

    store.toggleModifier("diagonal");
    store.toggleModifier("anti_knight");
    expect(store.toPayload()).toEqual({
      variant: "classic",
      grid: "0".repeat(81),
      cages: [],
      modifiers: ["anti_knight", "diagonal"],
    });

    // Undo removes anti_knight
    expect(store.undo()).toBe(true);
    expect(Array.from(store.getModifiers())).toEqual(["diagonal"]);

    // Redo restores anti_knight
    expect(store.redo()).toBe(true);
    expect(Array.from(store.getModifiers()).sort()).toEqual(["anti_knight", "diagonal"]);

    // Clearing all modifiers omits the field from toPayload()
    store.setModifiers([]);
    expect("modifiers" in store.toPayload()).toBe(false);
  });

  it("loads OCR results as editable user entries and clears low-confidence flags on edit", () => {
    const store = new BoardStore();
    const ocrGrid = `530070000${"0".repeat(72)}`;
    store.loadOcrResult(ocrGrid, [0, 4, 999, -1]);

    expect(store.values[0]).toBe(5);
    expect(store.origins[0]).toBe("user");
    expect(store.values[4]).toBe(7);
    expect(store.origins[4]).toBe("user");
    expect(Array.from(store.getLowConfidenceCells()).sort((a, b) => a - b)).toEqual([0, 4]);

    // User fixes misread digit at cell 0 -> value updates and low-confidence flag clears
    store.selectCell(0);
    store.enterDigit(6);
    expect(store.values[0]).toBe(6);
    expect(store.getLowConfidenceCells().has(0)).toBe(false);
    expect(store.getLowConfidenceCells().has(4)).toBe(true);

    // User confirms same digit at cell 4 -> low-confidence flag also clears
    store.selectCell(4);
    store.enterDigit(7);
    expect(store.values[4]).toBe(7);
    expect(store.getLowConfidenceCells().size).toBe(0);
  });
});

describe("reconstructWalkthroughStep", () => {
  it("deterministically replays forward and backward across solve steps", () => {
    const initialGrid = `530070000${"0".repeat(72)}`;
    const steps = createWalkthroughSteps();

    // Before step 0
    const before = reconstructWalkthroughStep(initialGrid, steps, -1);
    expect(before.stepIndex).toBe(-1);
    expect(before.activeStep).toBeNull();
    expect(before.values[coordToIndex(0, 2)]).toBe(0);
    expect(before.highlightCells.size).toBe(0);
    expect(before.targetCells.size).toBe(0);

    // Step 0
    const step0 = reconstructWalkthroughStep(initialGrid, steps, 0);
    expect(step0.stepIndex).toBe(0);
    expect(step0.activeStep?.technique).toBe("naked_single");
    expect(step0.values[coordToIndex(0, 2)]).toBe(4);
    expect(step0.values[coordToIndex(1, 0)]).toBe(0);
    expect(Array.from(step0.highlightCells).sort((a, b) => a - b)).toEqual([0, 1]);
    expect(Array.from(step0.targetCells)).toEqual([2]);

    // Step 1 (and clamped out-of-bounds index 99)
    const step1 = reconstructWalkthroughStep(initialGrid, steps, 99);
    expect(step1.stepIndex).toBe(1);
    expect(step1.values[coordToIndex(0, 2)]).toBe(4);
    expect(step1.values[coordToIndex(1, 0)]).toBe(6);
    expect(step1.eliminatedByCell.get(coordToIndex(0, 3))).toEqual([2, 6]);
    expect(step1.targetCells.has(coordToIndex(1, 0))).toBe(true);
    expect(step1.targetCells.has(coordToIndex(0, 3))).toBe(true);

    // Scrubbing backward to step 0 produces identical snapshot
    const backTo0 = reconstructWalkthroughStep(initialGrid, steps, 0);
    expect(backTo0.values).toEqual(step0.values);
    expect(backTo0.eliminatedByCell.size).toBe(0);
  });
});
