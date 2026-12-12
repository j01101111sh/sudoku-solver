/**
 * Pure reactive state store for the interactive Classic and Killer Sudoku board.
 *
 * Manages 81 cells, pencil marks (corner and center), multi-cell selection,
 * keyboard navigation, undo/redo history, Killer cage construction/splitting,
 * real-time Classic + Killer conflict detection, and Django JSON payload export.
 */

import {
  areCellsContiguous,
  computeCageIntegrity,
  coordToIndex,
  indexToCoord,
  MAX_CAGE_SUM,
  MIN_CAGE_SUM,
} from "./killerCages";
import {
  BOARD_SIZE,
  BOX_SIZE,
  CELL_COUNT,
  FULL_BOARD_SUM,
  type CageIntegritySummary,
  type CellCoord,
  type CellOrigin,
  type KillerCage,
  type PencilMode,
  type PresetPuzzle,
  type PuzzleVariant,
  type VariantModifier,
} from "./types";

/** Maximum number of undo history snapshots retained in memory. */
const MAX_HISTORY_LENGTH = 200;

/** Orthogonal neighbor offsets used when splitting non-contiguous cage remnants. */
const ORTHOGONAL_DELTAS: readonly (readonly [number, number])[] = [
  [-1, 0],
  [0, 1],
  [1, 0],
  [0, -1],
];

/** Chess knight-move offsets used for Anti-Knight Sudoku conflict checks. */
const KNIGHT_DELTAS: readonly (readonly [number, number])[] = [
  [-2, -1],
  [-2, 1],
  [-1, -2],
  [-1, 2],
  [1, -2],
  [1, 2],
  [2, -1],
  [2, 1],
];

/** Chess king-move (8-adjacent) offsets used for Anti-King Sudoku conflict checks. */
const KING_DELTAS: readonly (readonly [number, number])[] = [
  [-1, -1],
  [-1, 0],
  [-1, 1],
  [0, -1],
  [0, 1],
  [1, -1],
  [1, 0],
  [1, 1],
];

/** Result returned by {@link BoardStore.createCageFromSelection}. */
export type CreateCageResult =
  | { readonly ok: true; readonly cage: KillerCage }
  | { readonly ok: false; readonly error: string };

/** Internal immutable snapshot saved on the undo/redo stacks. */
interface BoardHistorySnapshot {
  readonly values: readonly number[];
  readonly origins: readonly CellOrigin[];
  readonly cornerNotes: readonly ReadonlySet<number>[];
  readonly centerNotes: readonly ReadonlySet<number>[];
  readonly variant: PuzzleVariant;
  readonly modifiers: readonly VariantModifier[];
  readonly lowConfidenceCells: readonly number[];
  readonly cages: readonly KillerCage[];
  readonly nextCageId: number;
}

/**
 * Checks whether a numeric value is a valid flat cell index in `0..80`.
 *
 * @param index - Candidate cell index.
 * @returns `true` if `index` is an integer in `0..80`.
 */
function isValidCellIndex(index: number): boolean {
  return Number.isInteger(index) && index >= 0 && index < CELL_COUNT;
}

/**
 * Checks whether a numeric value is a valid Sudoku digit in `1..9`.
 *
 * @param digit - Candidate Sudoku digit.
 * @returns `true` if `digit` is an integer in `1..9`.
 */
function isValidDigit(digit: number): boolean {
  return Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE;
}

/**
 * Clamps a cage target sum into the mathematically achievable bounds for `size`.
 *
 * @param sum - Desired sum.
 * @param size - Number of cells in the cage (`1..9`).
 * @returns Sum clamped into `[MIN_CAGE_SUM[size], MAX_CAGE_SUM[size]]`.
 */
function clampCageSum(sum: number, size: number): number {
  const minSum = MIN_CAGE_SUM[size] ?? 1;
  const maxSum = MAX_CAGE_SUM[size] ?? 45;
  return Math.min(maxSum, Math.max(minSum, Math.round(sum)));
}

/**
 * Splits a set of flat cell indices into 4-connected (orthogonally contiguous)
 * components, each sorted in ascending flat-index order.
 *
 * @param indices - Flat cell indices in `0..80`.
 * @returns Array of sorted index arrays, one per connected component.
 */
function splitIntoConnectedComponents(indices: readonly number[]): number[][] {
  const remaining = new Set<number>(indices);
  const components: number[][] = [];
  const sortedAll = Array.from(remaining).sort((a, b) => a - b);

  for (const start of sortedAll) {
    if (!remaining.has(start)) {
      continue;
    }

    const component: number[] = [];
    const queue: number[] = [start];
    remaining.delete(start);
    let head = 0;

    while (head < queue.length) {
      const current = queue[head];
      head += 1;
      if (current === undefined) {
        continue;
      }
      component.push(current);

      const row = Math.floor(current / BOARD_SIZE);
      const col = current % BOARD_SIZE;

      for (const [dRow, dCol] of ORTHOGONAL_DELTAS) {
        const nextRow = row + dRow;
        const nextCol = col + dCol;
        if (nextRow < 0 || nextRow >= BOARD_SIZE || nextCol < 0 || nextCol >= BOARD_SIZE) {
          continue;
        }
        const neighbor = nextRow * BOARD_SIZE + nextCol;
        if (remaining.has(neighbor)) {
          remaining.delete(neighbor);
          queue.push(neighbor);
        }
      }
    }

    component.sort((a, b) => a - b);
    components.push(component);
  }

  return components;
}

/**
 * Parses an 81-character grid string (`0`-`9` or `.`) into an 81-number array.
 *
 * @param rawGrid - Puzzle or solution grid string; whitespace is ignored.
 * @returns 81-element array of digits in `0..9`.
 * @throws {RangeError} When the stripped string does not have length 81 or has invalid characters.
 */
function parseGridString(rawGrid: string): number[] {
  const cleaned = rawGrid.replace(/\s+/g, "");
  if (cleaned.length !== CELL_COUNT) {
    throw new RangeError(
      `Grid string must contain exactly ${String(CELL_COUNT)} cells, got ${String(cleaned.length)}.`,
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
      throw new RangeError(`Grid string contains invalid character "${ch}" at index ${String(i)}.`);
    }
  }
  return values;
}

/**
 * Deep-clones an array of 81 digit note sets into independent `Set<number>` copies.
 *
 * @param notes - Source array of note sets.
 * @returns Cloned array of `Set<number>`.
 */
function cloneNoteSets(notes: readonly ReadonlySet<number>[]): Set<number>[] {
  return notes.map((set) => new Set<number>(set));
}

/**
 * Deep-clones a list of {@link KillerCage} objects.
 *
 * @param cages - Source cages.
 * @returns Cloned array of immutable {@link KillerCage} instances.
 */
function cloneCages(cages: readonly KillerCage[]): KillerCage[] {
  return cages.map((cage) => ({
    id: cage.id,
    cells: cage.cells.map((cell) => ({ row: cell.row, col: cell.col })),
    targetSum: cage.targetSum,
  }));
}

/**
 * Reactive domain store managing a 9x9 Classic or Killer Sudoku board,
 * pencil marks, multi-cell selection, undo/redo history, and cage constraints.
 */
export class BoardStore {
  private _values: number[];
  private _origins: CellOrigin[];
  private _cornerNotes: Set<number>[];
  private _centerNotes: Set<number>[];
  private _variant: PuzzleVariant;
  private _modifiers: Set<VariantModifier>;
  private _lowConfidenceCells: Set<number>;
  private _cages: KillerCage[];
  private _selectedCells: Set<number>;
  private _activeCell: number;
  private _pencilMode: PencilMode;
  private _nextCageId: number;
  private _undoStack: BoardHistorySnapshot[];
  private _redoStack: BoardHistorySnapshot[];
  private readonly _listeners: Set<() => void>;

  /**
   * Initializes an empty 9x9 Classic Sudoku board with cell `0` selected.
   */
  public constructor() {
    this._values = Array.from({ length: CELL_COUNT }, () => 0);
    this._origins = Array.from({ length: CELL_COUNT }, () => "empty");
    this._cornerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._centerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._variant = "classic";
    this._modifiers = new Set<VariantModifier>();
    this._lowConfidenceCells = new Set<number>();
    this._cages = [];
    this._selectedCells = new Set<number>([0]);
    this._activeCell = 0;
    this._pencilMode = "none";
    this._nextCageId = 1;
    this._undoStack = [];
    this._redoStack = [];
    this._listeners = new Set<() => void>();
  }

  /** Flat 81-element array of cell digits (`0` for empty, `1..9` for filled). */
  public get values(): readonly number[] {
    return this._values;
  }

  /** Flat 81-element array of cell value origins (`"empty" | "given" | "user" | "solved"`). */
  public get origins(): readonly CellOrigin[] {
    return this._origins;
  }

  /** Flat 81-element array of corner pencil-mark digit sets. */
  public get cornerNotes(): readonly ReadonlySet<number>[] {
    return this._cornerNotes;
  }

  /** Flat 81-element array of center pencil-mark digit sets. */
  public get centerNotes(): readonly ReadonlySet<number>[] {
    return this._centerNotes;
  }

  /** Active Sudoku rule variant (`"classic"` or `"killer"`). */
  public get variant(): PuzzleVariant {
    return this._variant;
  }

  /** All Killer Sudoku cages currently defined on the board. */
  public get cages(): readonly KillerCage[] {
    return this._cages;
  }

  /** Copy of the currently selected flat cell indices (`0..80`). */
  public get selectedCells(): Set<number> {
    return new Set<number>(this._selectedCells);
  }

  /** Primary focused flat cell index (`0..80`). */
  public get activeCell(): number {
    return this._activeCell;
  }

  /** Currently active pencil-mark entry mode (`"none" | "corner" | "center"`). */
  public get pencilMode(): PencilMode {
    return this._pencilMode;
  }

  /** `true` when at least one previous board state is available to undo. */
  public get canUndo(): boolean {
    return this._undoStack.length > 0;
  }

  /** `true` when at least one undone board state is available to redo. */
  public get canRedo(): boolean {
    return this._redoStack.length > 0;
  }

  /**
   * Registers a listener notified whenever board state or selection changes.
   *
   * @param listener - Callback invoked synchronously after each state mutation.
   * @returns Unsubscribe function that removes `listener`.
   */
  public subscribe(listener: () => void): () => void {
    this._listeners.add(listener);
    return (): void => {
      this._listeners.delete(listener);
    };
  }

  /**
   * Selects a single cell or adds it to the active multi-cell selection.
   *
   * @param index - Flat cell index in `0..80`.
   * @param additive - When `true`, preserves existing selected cells. Defaults to `false`.
   */
  public selectCell(index: number, additive = false): void {
    if (!isValidCellIndex(index)) {
      return;
    }

    if (additive) {
      this._selectedCells.add(index);
    } else {
      this._selectedCells = new Set<number>([index]);
    }
    this._activeCell = index;
    this.notify();
  }

  /**
   * Replaces the active selection with all valid indices in `indices`.
   *
   * @param indices - Iterable of flat cell indices (`0..80`).
   */
  public selectRange(indices: Iterable<number>): void {
    const next = new Set<number>();
    let lastValid: number | undefined;

    for (const idx of indices) {
      if (isValidCellIndex(idx)) {
        next.add(idx);
        lastValid = idx;
      }
    }

    if (next.size === 0 || lastValid === undefined) {
      return;
    }

    this._selectedCells = next;
    this._activeCell = lastValid;
    this.notify();
  }

  /**
   * Moves keyboard focus by `(dRow, dCol)` from `activeCell`, clamping to board edges.
   *
   * @param dRow - Vertical row delta (for example, `-1` for Up, `1` for Down).
   * @param dCol - Horizontal column delta (for example, `-1` for Left, `1` for Right).
   * @param extendSelection - When `true`, adds the destination cell to `selectedCells`.
   */
  public moveFocus(dRow: number, dCol: number, extendSelection = false): void {
    const current = indexToCoord(this._activeCell);
    const nextRow = Math.min(BOARD_SIZE - 1, Math.max(0, current.row + dRow));
    const nextCol = Math.min(BOARD_SIZE - 1, Math.max(0, current.col + dCol));
    const nextIndex = coordToIndex(nextRow, nextCol);

    this._activeCell = nextIndex;
    if (extendSelection) {
      this._selectedCells.add(nextIndex);
    } else {
      this._selectedCells = new Set<number>([nextIndex]);
    }
    this.notify();
  }

  /**
   * Enters a digit (`1..9`) into all selected non-locked (`origin !== "given"`) cells,
   * respecting the active {@link PencilMode}.
   *
   * - `"none"`: places the digit with origin `"user"` and clears cell pencil marks.
   * - `"corner"` / `"center"`: toggles the digit in the respective pencil-mark set
   *   for selected empty cells (if every target empty cell already contains `digit`,
   *   removes it from all of them; otherwise adds it to all of them).
   * - Passing `0` delegates to {@link clearSelected}.
   *
   * @param digit - Digit in `1..9` (or `0` to clear selected cells).
   */
  public enterDigit(digit: number): void {
    if (digit === 0) {
      this.clearSelected();
      return;
    }
    if (!isValidDigit(digit)) {
      return;
    }

    const editableIndices = Array.from(this._selectedCells).filter(
      (idx) => this._origins[idx] !== "given",
    );
    if (editableIndices.length === 0) {
      return;
    }

    if (this._pencilMode === "none") {
      let changed = false;
      for (const idx of editableIndices) {
        const corner = this._cornerNotes[idx];
        const center = this._centerNotes[idx];
        if (
          this._values[idx] !== digit ||
          this._origins[idx] !== "user" ||
          this._lowConfidenceCells.has(idx) ||
          (corner !== undefined && corner.size > 0) ||
          (center !== undefined && center.size > 0)
        ) {
          changed = true;
          break;
        }
      }
      if (!changed) {
        return;
      }

      this.pushUndoSnapshot();
      for (const idx of editableIndices) {
        this._values[idx] = digit;
        this._origins[idx] = "user";
        this._lowConfidenceCells.delete(idx);
        this._cornerNotes[idx]?.clear();
        this._centerNotes[idx]?.clear();
      }
      this.notify();
      return;
    }

    const emptyEditable = editableIndices.filter((idx) => (this._values[idx] ?? 0) === 0);
    if (emptyEditable.length === 0) {
      return;
    }

    const noteBuckets = this._pencilMode === "corner" ? this._cornerNotes : this._centerNotes;
    const allAlreadyHaveDigit = emptyEditable.every((idx) => noteBuckets[idx]?.has(digit) === true);

    this.pushUndoSnapshot();
    for (const idx of emptyEditable) {
      const bucket = noteBuckets[idx];
      if (bucket === undefined) {
        continue;
      }
      if (allAlreadyHaveDigit) {
        bucket.delete(digit);
      } else {
        bucket.add(digit);
      }
    }
    this.notify();
  }

  /**
   * Clears values and pencil marks on all selected non-locked (`origin !== "given"`) cells.
   */
  public clearSelected(): void {
    const editableIndices = Array.from(this._selectedCells).filter(
      (idx) => this._origins[idx] !== "given",
    );
    if (editableIndices.length === 0) {
      return;
    }

    let changed = false;
    for (const idx of editableIndices) {
      const corner = this._cornerNotes[idx];
      const center = this._centerNotes[idx];
      if (
        (this._values[idx] ?? 0) !== 0 ||
        this._origins[idx] !== "empty" ||
        this._lowConfidenceCells.has(idx) ||
        (corner !== undefined && corner.size > 0) ||
        (center !== undefined && center.size > 0)
      ) {
        changed = true;
        break;
      }
    }
    if (!changed) {
      return;
    }

    this.pushUndoSnapshot();
    for (const idx of editableIndices) {
      this._values[idx] = 0;
      this._origins[idx] = "empty";
      this._lowConfidenceCells.delete(idx);
      this._cornerNotes[idx]?.clear();
      this._centerNotes[idx]?.clear();
    }
    this.notify();
  }

  /**
   * Toggles or cycles the active pencil-mark entry mode.
   *
   * - When `mode` is provided: activates `mode`, or switches back to `"none"` if
   *   `mode` is already active.
   * - When `mode` is omitted: cycles `"none" -> "corner" -> "center" -> "none"`.
   *
   * @param mode - Optional explicit target {@link PencilMode}.
   * @returns The newly active {@link PencilMode}.
   */
  public togglePencilMode(mode?: PencilMode): PencilMode {
    if (mode !== undefined) {
      this._pencilMode = this._pencilMode === mode ? "none" : mode;
    } else if (this._pencilMode === "none") {
      this._pencilMode = "corner";
    } else if (this._pencilMode === "corner") {
      this._pencilMode = "center";
    } else {
      this._pencilMode = "none";
    }
    this.notify();
    return this._pencilMode;
  }

  /**
   * Switches the active puzzle variant (`"classic"` or `"killer"`).
   *
   * @param variant - Target puzzle variant.
   */
  public setVariant(variant: PuzzleVariant): void {
    if (this._variant === variant) {
      return;
    }
    this.pushUndoSnapshot();
    this._variant = variant;
    this.notify();
  }

  /**
   * Enables, disables, or flips a composable {@link VariantModifier}
   * (`"diagonal"`, `"anti_knight"`, or `"anti_king"`).
   *
   * @param mod - Variant modifier to toggle.
   * @param enabled - Optional explicit enabled state; omits to flip the current state.
   * @returns The resulting enabled state for `mod`.
   */
  public toggleModifier(mod: VariantModifier, enabled?: boolean): boolean {
    const currentlyEnabled = this._modifiers.has(mod);
    const nextEnabled = enabled ?? !currentlyEnabled;
    if (nextEnabled === currentlyEnabled) {
      return currentlyEnabled;
    }
    this.pushUndoSnapshot();
    if (nextEnabled) {
      this._modifiers.add(mod);
    } else {
      this._modifiers.delete(mod);
    }
    this.notify();
    return nextEnabled;
  }

  /**
   * Replaces the active set of {@link VariantModifier} flags.
   *
   * @param mods - Iterable of modifiers to activate.
   */
  public setModifiers(mods: Iterable<VariantModifier>): void {
    const next = new Set<VariantModifier>(mods);
    if (
      next.size === this._modifiers.size &&
      Array.from(next).every((mod) => this._modifiers.has(mod))
    ) {
      return;
    }
    this.pushUndoSnapshot();
    this._modifiers = next;
    this.notify();
  }

  /**
   * Returns a read-only copy of the currently active {@link VariantModifier} flags.
   *
   * @returns Read-only set of active modifiers.
   */
  public getModifiers(): ReadonlySet<VariantModifier> {
    return new Set<VariantModifier>(this._modifiers);
  }

  /**
   * Loads an OCR-extracted 81-character grid into the board as editable `"user"`
   * entries so the user can review and correct low-confidence digits before solving.
   *
   * @param grid81 - 81-character extracted grid string (`0`-`9` or `.`).
   * @param lowConfidenceCells - Flat cell indices (`0..80`) flagged for human review.
   * @throws {RangeError} When `grid81` is malformed.
   */
  public loadOcrResult(grid81: string, lowConfidenceCells: readonly number[]): void {
    const parsedValues = parseGridString(grid81);
    const parsedOrigins: CellOrigin[] = parsedValues.map((digit) =>
      digit === 0 ? "empty" : "user",
    );
    const flagged = new Set<number>();
    for (const idx of lowConfidenceCells) {
      if (isValidCellIndex(idx)) {
        flagged.add(idx);
      }
    }

    this.pushUndoSnapshot();
    this._values = parsedValues;
    this._origins = parsedOrigins;
    this._cornerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._centerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._lowConfidenceCells = flagged;
    this._selectedCells = new Set<number>([0]);
    this._activeCell = 0;
    this.notify();
  }

  /**
   * Returns a read-only set of flat cell indices (`0..80`) currently flagged as
   * low-confidence from OCR extraction and awaiting user review.
   *
   * @returns Read-only set of low-confidence cell indices.
   */
  public getLowConfidenceCells(): ReadonlySet<number> {
    return new Set<number>(this._lowConfidenceCells);
  }

  /**
   * Loads a curated Classic or Killer {@link PresetPuzzle} into the board.
   *
   * Non-zero preset digits are locked with origin `"given"`.
   *
   * @param preset - Curated preset puzzle matching Django's preset schema.
   * @throws {RangeError} When `preset.grid` is malformed.
   */
  public loadPreset(preset: PresetPuzzle): void {
    const parsedValues = parseGridString(preset.grid);
    const parsedOrigins: CellOrigin[] = parsedValues.map((digit) =>
      digit === 0 ? "empty" : "given",
    );

    const parsedCages: KillerCage[] = preset.cages.map((rawCage, index) => {
      const sortedCoords: CellCoord[] = rawCage.cells
        .map(([row, col]) => {
          const flat = coordToIndex(row, col);
          return indexToCoord(flat);
        })
        .sort((a, b) => coordToIndex(a.row, a.col) - coordToIndex(b.row, b.col));

      return {
        id: index + 1,
        cells: sortedCoords,
        targetSum: rawCage.target_sum,
      };
    });

    this.pushUndoSnapshot();
    this._values = parsedValues;
    this._origins = parsedOrigins;
    this._cornerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._centerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._variant = preset.variant;
    this._modifiers = new Set<VariantModifier>(preset.modifiers ?? []);
    this._lowConfidenceCells = new Set<number>();
    this._cages = parsedCages;
    this._nextCageId = parsedCages.length + 1;
    this._selectedCells = new Set<number>([0]);
    this._activeCell = 0;
    this.notify();
  }

  /**
   * Applies an 81-character solved grid string onto the board.
   *
   * Empty cells (and any non-given user cells differing from the solution) are
   * populated with origin `"solved"` and have their pencil marks cleared.
   * Existing `"given"` cells and matching `"user"` cells retain their origins.
   *
   * @param solution81 - 81-character solved grid string.
   * @throws {RangeError} When `solution81` is malformed.
   */
  public applySolution(solution81: string): void {
    const solvedValues = parseGridString(solution81);
    this.pushUndoSnapshot();

    for (let i = 0; i < CELL_COUNT; i += 1) {
      const solvedDigit = solvedValues[i] ?? 0;
      const currentValue = this._values[i] ?? 0;
      const currentOrigin = this._origins[i] ?? "empty";

      if (currentOrigin === "given" || solvedDigit === 0) {
        continue;
      }

      if (currentValue === 0 || currentValue !== solvedDigit) {
        this._values[i] = solvedDigit;
        this._origins[i] = "solved";
        this._cornerNotes[i]?.clear();
        this._centerNotes[i]?.clear();
      }
    }

    this._lowConfidenceCells.clear();
    this.notify();
  }

  /**
   * Resets all 81 cells, pencil marks, and Killer cages to an empty board while
   * preserving the active {@link PuzzleVariant} and variant modifiers.
   */
  public clearBoard(): void {
    this.pushUndoSnapshot();
    this._values = Array.from({ length: CELL_COUNT }, () => 0);
    this._origins = Array.from({ length: CELL_COUNT }, () => "empty");
    this._cornerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._centerNotes = Array.from({ length: CELL_COUNT }, () => new Set<number>());
    this._lowConfidenceCells = new Set<number>();
    this._cages = [];
    this._nextCageId = 1;
    this._selectedCells = new Set<number>([0]);
    this._activeCell = 0;
    this.notify();
  }

  /**
   * Restores the most recent board state from the undo stack.
   *
   * @returns `true` if a snapshot was restored, or `false` if the undo stack is empty.
   */
  public undo(): boolean {
    const previous = this._undoStack.pop();
    if (previous === undefined) {
      return false;
    }

    this._redoStack.push(this.captureSnapshot());
    this.restoreSnapshot(previous);
    this.notify();
    return true;
  }

  /**
   * Re-applies the most recently undone board state from the redo stack.
   *
   * @returns `true` if a snapshot was re-applied, or `false` if the redo stack is empty.
   */
  public redo(): boolean {
    const next = this._redoStack.pop();
    if (next === undefined) {
      return false;
    }

    this._undoStack.push(this.captureSnapshot());
    this.restoreSnapshot(next);
    this.notify();
    return true;
  }

  /**
   * Creates a new Killer cage from `selectedCells` with the specified `targetSum`.
   *
   * Validates cage size (`1..9`), orthogonal contiguity, and achievable sum bounds.
   * Any existing cages overlapping the selection are shrunk or split into contiguous
   * remnants (or removed if fully overwritten).
   *
   * @param targetSum - Required sum of distinct digits in the new cage.
   * @returns Discriminated result containing the newly created cage or a validation error.
   */
  public createCageFromSelection(targetSum: number): CreateCageResult {
    const selectedIndices = Array.from(this._selectedCells).sort((a, b) => a - b);
    const size = selectedIndices.length;

    if (size < 1 || size > BOARD_SIZE) {
      return {
        ok: false,
        error: `A Killer cage must contain between 1 and ${String(BOARD_SIZE)} cells, got ${String(size)}.`,
      };
    }

    if (!areCellsContiguous(selectedIndices)) {
      return {
        ok: false,
        error: "Selected cells must be orthogonally contiguous to form a Killer cage.",
      };
    }

    const minSum = MIN_CAGE_SUM[size] ?? 1;
    const maxSum = MAX_CAGE_SUM[size] ?? 45;
    if (!Number.isInteger(targetSum) || targetSum < minSum || targetSum > maxSum) {
      return {
        ok: false,
        error: `Target sum for a ${String(size)}-cell cage must be an integer between ${String(minSum)} and ${String(maxSum)}.`,
      };
    }

    const selectedSet = new Set<number>(selectedIndices);
    this.pushUndoSnapshot();

    const updatedCages: KillerCage[] = [];
    for (const existing of this._cages) {
      const existingIndices = existing.cells.map((cell) => coordToIndex(cell.row, cell.col));
      const remainingIndices = existingIndices.filter((idx) => !selectedSet.has(idx));

      if (remainingIndices.length === existingIndices.length) {
        updatedCages.push(existing);
        continue;
      }

      if (remainingIndices.length === 0) {
        continue;
      }

      const wasStrictSubset =
        existingIndices.length - remainingIndices.length === selectedIndices.length;
      const components = splitIntoConnectedComponents(remainingIndices);

      for (let compIdx = 0; compIdx < components.length; compIdx += 1) {
        const component = components[compIdx];
        if (component === undefined || component.length === 0) {
          continue;
        }
        const rawSum =
          components.length === 1 && wasStrictSubset
            ? existing.targetSum - targetSum
            : existing.targetSum;
        const adjustedSum = clampCageSum(rawSum, component.length);
        const cageId = compIdx === 0 ? existing.id : this._nextCageId++;

        updatedCages.push({
          id: cageId,
          cells: component.map((idx) => indexToCoord(idx)),
          targetSum: adjustedSum,
        });
      }
    }

    const newCage: KillerCage = {
      id: this._nextCageId++,
      cells: selectedIndices.map((idx) => indexToCoord(idx)),
      targetSum,
    };
    updatedCages.push(newCage);

    this._cages = updatedCages;
    this.notify();
    return { ok: true, cage: newCage };
  }

  /**
   * Deletes the Killer cage containing `cellIndex`, if one exists.
   *
   * @param cellIndex - Flat cell index in `0..80`.
   * @returns `true` if a cage was deleted, or `false` if no cage covered `cellIndex`.
   */
  public deleteCageAt(cellIndex: number): boolean {
    if (!isValidCellIndex(cellIndex)) {
      return false;
    }

    const targetCage = this.getCageAt(cellIndex);
    if (targetCage === null) {
      return false;
    }

    this.pushUndoSnapshot();
    this._cages = this._cages.filter((cage) => cage.id !== targetCage.id);
    this.notify();
    return true;
  }

  /**
   * Creates 1-cell Killer cages for every board cell not yet covered by a cage.
   *
   * Uses the cell's current digit (`1..9`) as the cage sum when filled; when a
   * single empty cell remains and `405 - currentSum` is in `1..9`, uses that
   * exact completing sum; otherwise defaults empty 1-cell cages to sum `1`.
   *
   * @returns Number of 1-cell cages newly created.
   */
  public autoFillRemainingSingleCages(): number {
    const covered = new Set<number>();
    let currentSum = 0;
    for (const cage of this._cages) {
      currentSum += cage.targetSum;
      for (const cell of cage.cells) {
        covered.add(coordToIndex(cell.row, cell.col));
      }
    }

    const uncovered: number[] = [];
    for (let idx = 0; idx < CELL_COUNT; idx += 1) {
      if (!covered.has(idx)) {
        uncovered.push(idx);
      }
    }

    if (uncovered.length === 0) {
      return 0;
    }

    this.pushUndoSnapshot();
    const added: KillerCage[] = [];

    for (const idx of uncovered) {
      const value = this._values[idx] ?? 0;
      let targetSum: number;
      if (isValidDigit(value)) {
        targetSum = value;
      } else if (uncovered.length === 1) {
        const deficit = FULL_BOARD_SUM - currentSum;
        targetSum = isValidDigit(deficit) ? deficit : 1;
      } else {
        targetSum = 1;
      }

      added.push({
        id: this._nextCageId++,
        cells: [indexToCoord(idx)],
        targetSum,
      });
    }

    this._cages = [...this._cages, ...added];
    this.notify();
    return added.length;
  }

  /**
   * Removes all Killer cages from the board without modifying cell values or notes.
   */
  public clearCages(): void {
    if (this._cages.length === 0) {
      return;
    }
    this.pushUndoSnapshot();
    this._cages = [];
    this._nextCageId = 1;
    this.notify();
  }

  /**
   * Computes the set of all flat cell indices currently participating in a rule conflict.
   *
   * Detects:
   * - Duplicate non-zero digits in any row, column, or 3x3 box.
   * - When `"diagonal"` is active: duplicates on main (`row === col`) and anti (`row + col === 8`) diagonals.
   * - When `"anti_knight"` is active: duplicates at knight-move offsets `(±1, ±2)` and `(±2, ±1)`.
   * - When `"anti_king"` is active: duplicates at adjacent 8 neighbors (`max(|dr|, |dc|) === 1`).
   * - In Killer mode (or whenever cages are checked under `"killer"`):
   *   - Duplicate non-zero digits within the same cage.
   *   - Partial or full cage sums exceeding `cage.targetSum`.
   *   - Completely filled cages whose sum does not equal `cage.targetSum`.
   *
   * @returns Read-only set of conflicting flat cell indices (`0..80`).
   */
  public getConflictCells(): ReadonlySet<number> {
    const conflicts = new Set<number>();

    // Helper to mark duplicate non-zero digits within a 9-cell Sudoku house.
    const markHouseDuplicates = (houseIndices: readonly number[]): void => {
      const byDigit = new Map<number, number[]>();
      for (const idx of houseIndices) {
        const digit = this._values[idx] ?? 0;
        if (!isValidDigit(digit)) {
          continue;
        }
        const bucket = byDigit.get(digit);
        if (bucket !== undefined) {
          bucket.push(idx);
        } else {
          byDigit.set(digit, [idx]);
        }
      }
      for (const positions of byDigit.values()) {
        if (positions.length > 1) {
          for (const idx of positions) {
            conflicts.add(idx);
          }
        }
      }
    };

    // Helper to mark duplicate non-zero digits across relative cell offset pairs.
    const markOffsetDuplicates = (deltas: readonly (readonly [number, number])[]): void => {
      for (let idx = 0; idx < CELL_COUNT; idx += 1) {
        const digit = this._values[idx] ?? 0;
        if (!isValidDigit(digit)) {
          continue;
        }
        const row = Math.floor(idx / BOARD_SIZE);
        const col = idx % BOARD_SIZE;
        for (const [dRow, dCol] of deltas) {
          const nextRow = row + dRow;
          const nextCol = col + dCol;
          if (nextRow < 0 || nextRow >= BOARD_SIZE || nextCol < 0 || nextCol >= BOARD_SIZE) {
            continue;
          }
          const neighbor = nextRow * BOARD_SIZE + nextCol;
          if ((this._values[neighbor] ?? 0) === digit) {
            conflicts.add(idx);
            conflicts.add(neighbor);
          }
        }
      }
    };

    // Rows and columns
    for (let r = 0; r < BOARD_SIZE; r += 1) {
      const rowIndices: number[] = [];
      const colIndices: number[] = [];
      for (let c = 0; c < BOARD_SIZE; c += 1) {
        rowIndices.push(r * BOARD_SIZE + c);
        colIndices.push(c * BOARD_SIZE + r);
      }
      markHouseDuplicates(rowIndices);
      markHouseDuplicates(colIndices);
    }

    // 3x3 boxes
    for (let boxRow = 0; boxRow < BOX_SIZE; boxRow += 1) {
      for (let boxCol = 0; boxCol < BOX_SIZE; boxCol += 1) {
        const boxIndices: number[] = [];
        for (let dr = 0; dr < BOX_SIZE; dr += 1) {
          for (let dc = 0; dc < BOX_SIZE; dc += 1) {
            boxIndices.push((boxRow * BOX_SIZE + dr) * BOARD_SIZE + (boxCol * BOX_SIZE + dc));
          }
        }
        markHouseDuplicates(boxIndices);
      }
    }

    // Diagonal Sudoku (Sudoku-X): main diagonal (row === col) & anti-diagonal (row + col === 8)
    if (this._modifiers.has("diagonal")) {
      const mainDiag: number[] = [];
      const antiDiag: number[] = [];
      for (let r = 0; r < BOARD_SIZE; r += 1) {
        mainDiag.push(r * BOARD_SIZE + r);
        antiDiag.push(r * BOARD_SIZE + (BOARD_SIZE - 1 - r));
      }
      markHouseDuplicates(mainDiag);
      markHouseDuplicates(antiDiag);
    }

    // Anti-Knight Sudoku: no identical digits a chess knight's move apart
    if (this._modifiers.has("anti_knight")) {
      markOffsetDuplicates(KNIGHT_DELTAS);
    }

    // Anti-King Sudoku: no identical digits in adjacent 8 neighbors
    if (this._modifiers.has("anti_king")) {
      markOffsetDuplicates(KING_DELTAS);
    }

    // Killer cage constraints
    if (this._variant === "killer") {
      for (const cage of this._cages) {
        const byDigit = new Map<number, number[]>();
        const filledIndices: number[] = [];
        let sum = 0;

        for (const cell of cage.cells) {
          const idx = coordToIndex(cell.row, cell.col);
          const digit = this._values[idx] ?? 0;
          if (!isValidDigit(digit)) {
            continue;
          }
          filledIndices.push(idx);
          sum += digit;

          const bucket = byDigit.get(digit);
          if (bucket !== undefined) {
            bucket.push(idx);
          } else {
            byDigit.set(digit, [idx]);
          }
        }

        // Duplicate digits within the cage
        for (const positions of byDigit.values()) {
          if (positions.length > 1) {
            for (const idx of positions) {
              conflicts.add(idx);
            }
          }
        }

        // Exceeded cage sum, or full cage not matching targetSum
        const isFull = filledIndices.length === cage.cells.length && cage.cells.length > 0;
        if (sum > cage.targetSum || (isFull && sum !== cage.targetSum)) {
          for (const idx of filledIndices) {
            conflicts.add(idx);
          }
        }
      }
    }

    return conflicts;
  }

  /**
   * Returns the Killer cage containing `cellIndex`, or `null` if unassigned.
   *
   * @param cellIndex - Flat cell index in `0..80`.
   * @returns Matching {@link KillerCage} or `null`.
   */
  public getCageAt(cellIndex: number): KillerCage | null {
    if (!isValidCellIndex(cellIndex)) {
      return null;
    }

    for (const cage of this._cages) {
      for (const cell of cage.cells) {
        if (coordToIndex(cell.row, cell.col) === cellIndex) {
          return cage;
        }
      }
    }
    return null;
  }

  /**
   * Returns real-time Killer cage partition coverage, sum-to-405 status, and
   * duplicate-digit cage IDs.
   *
   * @returns {@link CageIntegritySummary} for the current board state.
   */
  public getCageIntegrity(): CageIntegritySummary {
    return computeCageIntegrity(this._cages, this._values);
  }

  /**
   * Serializes the current board state into the exact JSON payload expected by
   * Django `POST /solve/` and `POST /hints/` (`sudoku_engine.models.SudokuPuzzle.from_dict`).
   *
   * Includes `"modifiers"` (sorted) only when at least one {@link VariantModifier} is active,
   * preserving the exact Epic 4/5 payload shape otherwise.
   *
   * @returns JSON-compatible payload object `{ variant, grid, cages, modifiers? }`.
   */
  public toPayload(): Record<string, unknown> {
    const payload: Record<string, unknown> = {
      variant: this._variant,
      grid: this._values.join(""),
      cages:
        this._variant === "killer"
          ? this._cages.map((cage) => ({
              cells: cage.cells.map((cell) => [cell.row, cell.col]),
              target_sum: cage.targetSum,
            }))
          : [],
    };
    if (this._modifiers.size > 0) {
      payload.modifiers = Array.from(this._modifiers).sort();
    }
    return payload;
  }

  /** Captures a deep immutable snapshot of the current undoable board state. */
  private captureSnapshot(): BoardHistorySnapshot {
    return {
      values: [...this._values],
      origins: [...this._origins],
      cornerNotes: cloneNoteSets(this._cornerNotes),
      centerNotes: cloneNoteSets(this._centerNotes),
      variant: this._variant,
      modifiers: Array.from(this._modifiers).sort(),
      lowConfidenceCells: Array.from(this._lowConfidenceCells).sort((a, b) => a - b),
      cages: cloneCages(this._cages),
      nextCageId: this._nextCageId,
    };
  }

  /** Restores undoable board fields from `snapshot`. */
  private restoreSnapshot(snapshot: BoardHistorySnapshot): void {
    this._values = [...snapshot.values];
    this._origins = [...snapshot.origins];
    this._cornerNotes = cloneNoteSets(snapshot.cornerNotes);
    this._centerNotes = cloneNoteSets(snapshot.centerNotes);
    this._variant = snapshot.variant;
    this._modifiers = new Set<VariantModifier>(snapshot.modifiers);
    this._lowConfidenceCells = new Set<number>(snapshot.lowConfidenceCells);
    this._cages = cloneCages(snapshot.cages);
    this._nextCageId = snapshot.nextCageId;
  }

  /** Saves the current state to the undo stack and clears redo history. */
  private pushUndoSnapshot(): void {
    this._undoStack.push(this.captureSnapshot());
    if (this._undoStack.length > MAX_HISTORY_LENGTH) {
      this._undoStack.shift();
    }
    this._redoStack = [];
  }

  /** Invokes all registered state subscribers. */
  private notify(): void {
    for (const listener of this._listeners) {
      listener();
    }
  }
}
