/**
 * Pure TypeScript Play Mode engine for Classic and Killer Sudoku.
 *
 * Provides auto-candidate computation (including Killer cage combination
 * filtering), peer pencil-mark pruning, configurable mistake detection,
 * full victory verification, elapsed time formatting, and resilient
 * `localStorage` progress persistence.
 */

import { getKillerCombinations } from "./combinations";
import { coordToIndex, indexToCoord } from "./killerCages";
import {
  BOARD_SIZE,
  BOX_SIZE,
  CELL_COUNT,
  type KillerCage,
  type PuzzleVariant,
} from "./types";

/** Active workspace operating mode (`"solver"` for authoring/solving, `"play"` for interactive play). */
export type WorkspaceMode = "solver" | "play";

/** Real-time mistake feedback policy during Play Mode. */
export type MistakeMode = "off" | "conflicts" | "solution";

/** Serializable Play Mode session record persisted per puzzle slug. */
export interface PlayProgressRecord {
  /** Unique puzzle slug identifying the saved session. */
  readonly slug: string;
  /** Flat 81-element array of cell digits (`0` for empty, `1..9` for filled). */
  readonly values: readonly number[];
  /** Flat 81-element array of corner pencil-mark digit lists (`1..9`). */
  readonly cornerNotes: readonly (readonly number[])[];
  /** Flat 81-element array of center pencil-mark digit lists (`1..9`). */
  readonly centerNotes: readonly (readonly number[])[];
  /** Accumulated active play time in non-negative seconds. */
  readonly elapsedSeconds: number;
  /** Total number of hints requested during this play session. */
  readonly hintsUsed: number;
  /** Total number of mistakes recorded during this play session. */
  readonly mistakesCount: number;
  /** Selected real-time mistake checking policy. */
  readonly mistakeMode: MistakeMode;
  /** Whether placing a digit automatically prunes matching peer pencil marks. */
  readonly autoCleanNotes: boolean;
  /** Whether the puzzle has been solved to a valid victory state. */
  readonly completed: boolean;
  /** Unix epoch timestamp in milliseconds when this record was last saved. */
  readonly updatedAt: number;
}

/** Storage key prefix for versioned Play Mode progress records. */
const PLAY_STORAGE_PREFIX = "sudoku:play:v1:";

/** Maximum valid sum of all 9 distinct Sudoku digits (`1 + ... + 9`). */
const MAX_CAGE_SUM = 45;

/** Regular expression matching a complete 81-character solved Sudoku grid (`1..9`). */
const VALID_SOLUTION_REGEX = /^[1-9]{81}$/;

/**
 * Checks whether a numeric value is a valid flat cell index in `0..80`.
 *
 * @param index - Candidate flat cell index.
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
 * Checks whether a numeric value is a valid board cell value in `0..9`.
 *
 * @param value - Candidate cell value (`0` for empty, `1..9` for filled).
 * @returns `true` if `value` is an integer in `0..9`.
 */
function isValidCellValue(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= BOARD_SIZE;
}

/**
 * Collects all flat peer indices in the same row, column, 3x3 box, or Killer cage
 * as `cellIndex`, excluding `cellIndex` itself.
 *
 * @param cellIndex - Valid flat cell index in `0..80`.
 * @param cages - Killer cages currently defined on the board.
 * @returns Set of peer flat cell indices (`0..80`), excluding `cellIndex`.
 */
function collectPeerIndices(cellIndex: number, cages: readonly KillerCage[]): Set<number> {
  const { row, col } = indexToCoord(cellIndex);
  const peers = new Set<number>();

  // Row and column peers
  for (let i = 0; i < BOARD_SIZE; i += 1) {
    peers.add(row * BOARD_SIZE + i);
    peers.add(i * BOARD_SIZE + col);
  }

  // 3x3 box peers
  const boxRowStart = Math.floor(row / BOX_SIZE) * BOX_SIZE;
  const boxColStart = Math.floor(col / BOX_SIZE) * BOX_SIZE;
  for (let dr = 0; dr < BOX_SIZE; dr += 1) {
    for (let dc = 0; dc < BOX_SIZE; dc += 1) {
      peers.add((boxRowStart + dr) * BOARD_SIZE + (boxColStart + dc));
    }
  }

  // Killer cage peers
  for (const cage of cages) {
    let containsCell = false;
    const cageIndices: number[] = [];
    for (const cell of cage.cells) {
      const idx = coordToIndex(cell.row, cell.col);
      cageIndices.push(idx);
      if (idx === cellIndex) {
        containsCell = true;
      }
    }
    if (containsCell) {
      for (const idx of cageIndices) {
        peers.add(idx);
      }
    }
  }

  peers.delete(cellIndex);
  return peers;
}

/**
 * Computes the set of digits (`1..9`) that can legally appear in empty cells of
 * a Killer cage based on its remaining cell count, remaining sum, and already
 * placed distinct digits.
 *
 * @param cage - Killer cage to evaluate.
 * @param values - Flat 81-element array of board digits (`0` for empty, `1..9` for filled).
 * @returns Set of digits (`1..9`) appearing in at least one valid remaining combination.
 */
function computeAllowedCageDigits(
  cage: KillerCage,
  values: readonly number[],
): ReadonlySet<number> {
  const placedDigits = new Set<number>();
  let placedSum = 0;
  let emptyCount = 0;

  for (const cell of cage.cells) {
    const idx = coordToIndex(cell.row, cell.col);
    const digit = values[idx] ?? 0;
    if (isValidDigit(digit)) {
      if (placedDigits.has(digit)) {
        // Duplicate digit already placed in the cage: no valid completion exists.
        return new Set<number>();
      }
      placedDigits.add(digit);
      placedSum += digit;
    } else {
      emptyCount += 1;
    }
  }

  if (emptyCount <= 0 || emptyCount > BOARD_SIZE) {
    return new Set<number>();
  }

  const remainingSum = cage.targetSum - placedSum;
  if (remainingSum < 1 || remainingSum > MAX_CAGE_SUM) {
    return new Set<number>();
  }

  const combos = getKillerCombinations(emptyCount, remainingSum, {
    exclude: Array.from(placedDigits),
  });

  const allowed = new Set<number>();
  for (const combo of combos) {
    for (const digit of combo) {
      allowed.add(digit);
    }
  }
  return allowed;
}

/**
 * Validates and normalizes an optional 81-character solution string.
 *
 * @param solution81 - Candidate 81-character solution string or `null`.
 * @returns Trimmed 81-character string of digits `1..9`, or `null` if absent or invalid.
 */
function normalizeSolution81(solution81: string | null): string | null {
  if (solution81 === null) {
    return null;
  }
  const trimmed = solution81.trim();
  return VALID_SOLUTION_REGEX.test(trimmed) ? trimmed : null;
}

/**
 * Safely resolves the browser's default `localStorage` object when available.
 *
 * @returns `localStorage` instance or `null` when unavailable or blocked by security policy.
 */
function getDefaultStorage(): Storage | null {
  try {
    if (
      typeof globalThis !== "undefined" &&
      "localStorage" in globalThis &&
      globalThis.localStorage !== undefined
    ) {
      return globalThis.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Computes legal candidate digits (`1..9`, sorted ascending) for every empty
 * cell (`values[i] === 0`) on the 9x9 board.
 *
 * Excludes digits already present in the cell's row, column, or 3x3 box.
 * In `"killer"` mode, also excludes digits already placed in the cell's cage
 * and any digit that cannot participate in a valid remaining cage combination
 * per {@link getKillerCombinations}.
 *
 * @param values - Flat 81-element array of cell digits (`0` for empty, `1..9` for filled).
 * @param cages - Killer cages currently defined on the board.
 * @param variant - Active Sudoku rule variant (`"classic"` or `"killer"`).
 * @returns Map from empty flat cell index (`0..80`) to its sorted candidate digits.
 */
export function computeAutoCandidates(
  values: readonly number[],
  cages: readonly KillerCage[],
  variant: PuzzleVariant,
): Map<number, number[]> {
  const rowUsed: Set<number>[] = Array.from({ length: BOARD_SIZE }, () => new Set<number>());
  const colUsed: Set<number>[] = Array.from({ length: BOARD_SIZE }, () => new Set<number>());
  const boxUsed: Set<number>[] = Array.from({ length: BOARD_SIZE }, () => new Set<number>());

  for (let i = 0; i < CELL_COUNT; i += 1) {
    const digit = values[i] ?? 0;
    if (!isValidDigit(digit)) {
      continue;
    }
    const row = Math.floor(i / BOARD_SIZE);
    const col = i % BOARD_SIZE;
    const box = Math.floor(row / BOX_SIZE) * BOX_SIZE + Math.floor(col / BOX_SIZE);
    rowUsed[row]?.add(digit);
    colUsed[col]?.add(digit);
    boxUsed[box]?.add(digit);
  }

  const cellAllowedCageDigits = new Map<number, ReadonlySet<number>>();
  if (variant === "killer") {
    for (const cage of cages) {
      const allowed = computeAllowedCageDigits(cage, values);
      for (const cell of cage.cells) {
        cellAllowedCageDigits.set(coordToIndex(cell.row, cell.col), allowed);
      }
    }
  }

  const candidates = new Map<number, number[]>();
  for (let i = 0; i < CELL_COUNT; i += 1) {
    if ((values[i] ?? 0) !== 0) {
      continue;
    }

    const row = Math.floor(i / BOARD_SIZE);
    const col = i % BOARD_SIZE;
    const box = Math.floor(row / BOX_SIZE) * BOX_SIZE + Math.floor(col / BOX_SIZE);
    const rSet = rowUsed[row];
    const cSet = colUsed[col];
    const bSet = boxUsed[box];
    const cageAllowed = variant === "killer" ? cellAllowedCageDigits.get(i) : undefined;

    const cellCandidates: number[] = [];
    for (let digit = 1; digit <= BOARD_SIZE; digit += 1) {
      if (rSet?.has(digit) || cSet?.has(digit) || bSet?.has(digit)) {
        continue;
      }
      if (cageAllowed !== undefined && !cageAllowed.has(digit)) {
        continue;
      }
      cellCandidates.push(digit);
    }

    candidates.set(i, cellCandidates);
  }

  return candidates;
}

/**
 * Purely prunes `digit` from the corner and center pencil-mark sets of every peer
 * sharing a row, column, 3x3 box, or Killer cage with `cellIndex` (excluding
 * `cellIndex` itself).
 *
 * Always returns newly allocated `Set<number>` arrays without mutating inputs.
 *
 * @param cellIndex - Flat cell index (`0..80`) where `digit` was placed.
 * @param digit - Placed Sudoku digit (`1..9`).
 * @param cages - Killer cages currently defined on the board.
 * @param cornerNotes - Current array of corner pencil-mark sets.
 * @param centerNotes - Current array of center pencil-mark sets.
 * @returns Fresh `{ cornerNotes, centerNotes }` arrays with peer marks pruned.
 */
export function prunePeerPencilMarks(
  cellIndex: number,
  digit: number,
  cages: readonly KillerCage[],
  cornerNotes: readonly ReadonlySet<number>[],
  centerNotes: readonly ReadonlySet<number>[],
): { readonly cornerNotes: Set<number>[]; readonly centerNotes: Set<number>[] } {
  const nextCorner = cornerNotes.map((set) => new Set<number>(set));
  const nextCenter = centerNotes.map((set) => new Set<number>(set));

  if (!isValidCellIndex(cellIndex) || !isValidDigit(digit)) {
    return { cornerNotes: nextCorner, centerNotes: nextCenter };
  }

  const peers = collectPeerIndices(cellIndex, cages);
  for (const peerIdx of peers) {
    nextCorner[peerIdx]?.delete(digit);
    nextCenter[peerIdx]?.delete(digit);
  }

  return { cornerNotes: nextCorner, centerNotes: nextCenter };
}

/**
 * Evaluates whether entering `digit` at `cellIndex` constitutes a mistake under
 * the active {@link MistakeMode}.
 *
 * - `"off"`: always returns `false`.
 * - `"conflicts"`: returns `true` if `digit` duplicates a peer in the same row,
 *   column, 3x3 box, or Killer cage, causes a cage's running sum to exceed
 *   `targetSum`, or completes a cage whose sum does not equal `targetSum`.
 * - `"solution"`: returns `true` if `solution81` is a valid 81-character solution
 *   and `Number(solution81[cellIndex]) !== digit`; falls back to `"conflicts"`
 *   when `solution81` is `null` or invalid.
 *
 * @param cellIndex - Flat cell index in `0..80`.
 * @param digit - Entered Sudoku digit (`1..9`).
 * @param values - Flat 81-element board digit array (before or after placing `digit`).
 * @param cages - Killer cages currently defined on the board.
 * @param solution81 - Optional 81-character solved grid string, or `null`.
 * @param mode - Active mistake checking policy.
 * @returns `true` if the entry is a mistake under `mode`, otherwise `false`.
 */
export function isEntryMistake(
  cellIndex: number,
  digit: number,
  values: readonly number[],
  cages: readonly KillerCage[],
  solution81: string | null,
  mode: MistakeMode,
): boolean {
  if (mode === "off" || !isValidCellIndex(cellIndex) || !isValidDigit(digit)) {
    return false;
  }

  if (mode === "solution") {
    const validSolution = normalizeSolution81(solution81);
    if (validSolution !== null) {
      return Number(validSolution.charAt(cellIndex)) !== digit;
    }
    // Fall back to conflict-based checking when no valid solution is available.
  }

  // Row, column, and 3x3 box duplicate check
  const { row, col } = indexToCoord(cellIndex);
  for (let i = 0; i < BOARD_SIZE; i += 1) {
    const rowPeer = row * BOARD_SIZE + i;
    if (rowPeer !== cellIndex && values[rowPeer] === digit) {
      return true;
    }
    const colPeer = i * BOARD_SIZE + col;
    if (colPeer !== cellIndex && values[colPeer] === digit) {
      return true;
    }
  }

  const boxRowStart = Math.floor(row / BOX_SIZE) * BOX_SIZE;
  const boxColStart = Math.floor(col / BOX_SIZE) * BOX_SIZE;
  for (let dr = 0; dr < BOX_SIZE; dr += 1) {
    for (let dc = 0; dc < BOX_SIZE; dc += 1) {
      const boxPeer = (boxRowStart + dr) * BOARD_SIZE + (boxColStart + dc);
      if (boxPeer !== cellIndex && values[boxPeer] === digit) {
        return true;
      }
    }
  }

  // Killer cage duplicate and sum check
  for (const cage of cages) {
    let containsCell = false;
    for (const cell of cage.cells) {
      if (coordToIndex(cell.row, cell.col) === cellIndex) {
        containsCell = true;
        break;
      }
    }
    if (!containsCell) {
      continue;
    }

    let runningSum = digit;
    let filledCount = 1;
    for (const cell of cage.cells) {
      const idx = coordToIndex(cell.row, cell.col);
      if (idx === cellIndex) {
        continue;
      }
      const peerDigit = values[idx] ?? 0;
      if (!isValidDigit(peerDigit)) {
        continue;
      }
      if (peerDigit === digit) {
        return true;
      }
      runningSum += peerDigit;
      filledCount += 1;
    }

    if (runningSum > cage.targetSum) {
      return true;
    }
    if (filledCount === cage.cells.length && runningSum !== cage.targetSum) {
      return true;
    }
  }

  return false;
}

/**
 * Determines whether the current 81-cell board represents a complete, valid
 * Sudoku victory state.
 *
 * Verifies:
 * 1. All 81 cells contain integers in `1..9`.
 * 2. Every row, column, and 3x3 box contains each digit `1..9` exactly once.
 * 3. In `"killer"` mode, every cage contains distinct digits summing to `targetSum`.
 * 4. When `solution81` is non-null, the board matches `solution81` cell-for-cell.
 *
 * @param values - Flat 81-element array of board digits.
 * @param solution81 - Optional 81-character expected solution string, or `null`.
 * @param cages - Killer cages currently defined on the board.
 * @param variant - Active Sudoku rule variant (`"classic"` or `"killer"`).
 * @returns `true` if the board is a complete, valid solution, otherwise `false`.
 */
export function isVictoryState(
  values: readonly number[],
  solution81: string | null,
  cages: readonly KillerCage[],
  variant: PuzzleVariant,
): boolean {
  if (values.length !== CELL_COUNT) {
    return false;
  }

  // 1. All 81 cells must be filled with digits 1..9
  for (let i = 0; i < CELL_COUNT; i += 1) {
    const digit = values[i];
    if (digit === undefined || !isValidDigit(digit)) {
      return false;
    }
  }

  // 2. If a solution string is provided, it must be valid and match every cell
  if (solution81 !== null) {
    const validSolution = normalizeSolution81(solution81);
    if (validSolution === null) {
      return false;
    }
    for (let i = 0; i < CELL_COUNT; i += 1) {
      if (values[i] !== Number(validSolution.charAt(i))) {
        return false;
      }
    }
  }

  // 3. Every row, column, and 3x3 box must contain digits 1..9 exactly once
  for (let r = 0; r < BOARD_SIZE; r += 1) {
    const rowSeen = new Set<number>();
    const colSeen = new Set<number>();
    for (let c = 0; c < BOARD_SIZE; c += 1) {
      const rowVal = values[r * BOARD_SIZE + c];
      const colVal = values[c * BOARD_SIZE + r];
      if (rowVal === undefined || colVal === undefined) {
        return false;
      }
      rowSeen.add(rowVal);
      colSeen.add(colVal);
    }
    if (rowSeen.size !== BOARD_SIZE || colSeen.size !== BOARD_SIZE) {
      return false;
    }
  }

  for (let boxRow = 0; boxRow < BOX_SIZE; boxRow += 1) {
    for (let boxCol = 0; boxCol < BOX_SIZE; boxCol += 1) {
      const boxSeen = new Set<number>();
      for (let dr = 0; dr < BOX_SIZE; dr += 1) {
        for (let dc = 0; dc < BOX_SIZE; dc += 1) {
          const val = values[(boxRow * BOX_SIZE + dr) * BOARD_SIZE + (boxCol * BOX_SIZE + dc)];
          if (val === undefined) {
            return false;
          }
          boxSeen.add(val);
        }
      }
      if (boxSeen.size !== BOARD_SIZE) {
        return false;
      }
    }
  }

  // 4. In Killer mode, every cage must contain distinct digits summing to targetSum
  if (variant === "killer") {
    for (const cage of cages) {
      const seen = new Set<number>();
      let sum = 0;
      for (const cell of cage.cells) {
        const idx = coordToIndex(cell.row, cell.col);
        const digit = values[idx];
        if (digit === undefined || !isValidDigit(digit) || seen.has(digit)) {
          return false;
        }
        seen.add(digit);
        sum += digit;
      }
      if (sum !== cage.targetSum) {
        return false;
      }
    }
  }

  return true;
}

/**
 * Formats an elapsed duration in seconds as `MM:SS` (or `H:MM:SS` when at least
 * one full hour has elapsed).
 *
 * Negative, `NaN`, or non-finite inputs are clamped to `0` (`"00:00"`).
 *
 * @param totalSeconds - Elapsed time in seconds.
 * @returns Human-readable timer string (for example, `"04:09"` or `"1:02:05"`).
 */
export function formatElapsedTime(totalSeconds: number): string {
  const safeSeconds =
    Number.isFinite(totalSeconds) && totalSeconds > 0 ? Math.floor(totalSeconds) : 0;

  const hours = Math.floor(safeSeconds / 3600);
  const minutes = Math.floor((safeSeconds % 3600) / 60);
  const seconds = safeSeconds % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");

  if (hours > 0) {
    return `${String(hours)}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

/**
 * Builds the versioned `localStorage` key for a puzzle's Play Mode progress.
 *
 * @param slug - Unique puzzle slug.
 * @returns Storage key `"sudoku:play:v1:<slug>"`.
 */
export function playStorageKey(slug: string): string {
  return `${PLAY_STORAGE_PREFIX}${slug}`;
}

/**
 * Persists a {@link PlayProgressRecord} into `storage` (defaulting to
 * `globalThis.localStorage`), safely catching quota or security exceptions.
 *
 * @param record - Play progress record to serialize and store.
 * @param storage - Optional storage implementation with `setItem`.
 * @returns `true` if persisted successfully, or `false` if storage is unavailable or throws.
 */
export function savePlayProgress(
  record: PlayProgressRecord,
  storage?: Pick<Storage, "setItem">,
): boolean {
  const target = storage ?? getDefaultStorage();
  if (target === null) {
    return false;
  }

  try {
    target.setItem(playStorageKey(record.slug), JSON.stringify(record));
    return true;
  } catch {
    return false;
  }
}

/**
 * Validates that an unknown value is an 81-element array of pencil-mark digit
 * lists (`1..9`) and returns a normalized copy, or `null` if invalid.
 *
 * @param raw - Candidate deserialized notes array.
 * @returns Validated 81-element array of digit arrays, or `null`.
 */
function parseNotesArray(raw: unknown): number[][] | null {
  if (!Array.isArray(raw) || raw.length !== CELL_COUNT) {
    return null;
  }

  const parsed: number[][] = [];
  for (let i = 0; i < CELL_COUNT; i += 1) {
    const entry: unknown = raw[i];
    if (!Array.isArray(entry)) {
      return null;
    }
    const digits: number[] = [];
    for (const item of entry) {
      if (typeof item !== "number" || !isValidDigit(item)) {
        return null;
      }
      digits.push(item);
    }
    parsed.push(digits);
  }
  return parsed;
}

/**
 * Type guard validating that an unknown value is a supported {@link MistakeMode}.
 *
 * @param value - Candidate mistake mode value.
 * @returns `true` if `value` is `"off"`, `"conflicts"`, or `"solution"`.
 */
function isMistakeMode(value: unknown): value is MistakeMode {
  return value === "off" || value === "conflicts" || value === "solution";
}

/**
 * Loads and strictly validates a saved {@link PlayProgressRecord} for `slug`
 * from `storage` (defaulting to `globalThis.localStorage`).
 *
 * Returns `null` when no record exists, JSON is corrupt, the schema is invalid,
 * the stored slug does not match `slug`, or `storage.getItem` throws.
 *
 * @param slug - Unique puzzle slug to load.
 * @param storage - Optional storage implementation with `getItem`.
 * @returns Validated {@link PlayProgressRecord} or `null`.
 */
export function loadPlayProgress(
  slug: string,
  storage?: Pick<Storage, "getItem">,
): PlayProgressRecord | null {
  const target = storage ?? getDefaultStorage();
  if (target === null) {
    return null;
  }

  let raw: string | null;
  try {
    raw = target.getItem(playStorageKey(slug));
  } catch {
    return null;
  }

  if (raw === null) {
    return null;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }

  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return null;
  }

  const obj = parsed as Record<string, unknown>;

  if (typeof obj["slug"] !== "string" || obj["slug"] !== slug) {
    return null;
  }

  const rawValues = obj["values"];
  if (!Array.isArray(rawValues) || rawValues.length !== CELL_COUNT) {
    return null;
  }
  const values: number[] = [];
  for (let i = 0; i < CELL_COUNT; i += 1) {
    const val: unknown = rawValues[i];
    if (!isValidCellValue(val)) {
      return null;
    }
    values.push(val);
  }

  const cornerNotes = parseNotesArray(obj["cornerNotes"]);
  const centerNotes = parseNotesArray(obj["centerNotes"]);
  if (cornerNotes === null || centerNotes === null) {
    return null;
  }

  const elapsedSeconds = obj["elapsedSeconds"];
  if (
    typeof elapsedSeconds !== "number" ||
    !Number.isFinite(elapsedSeconds) ||
    elapsedSeconds < 0
  ) {
    return null;
  }

  const hintsUsed = obj["hintsUsed"];
  if (typeof hintsUsed !== "number" || !Number.isInteger(hintsUsed) || hintsUsed < 0) {
    return null;
  }

  const mistakesCount = obj["mistakesCount"];
  if (typeof mistakesCount !== "number" || !Number.isInteger(mistakesCount) || mistakesCount < 0) {
    return null;
  }

  const mistakeMode = obj["mistakeMode"];
  if (!isMistakeMode(mistakeMode)) {
    return null;
  }

  const autoCleanNotes = obj["autoCleanNotes"];
  if (typeof autoCleanNotes !== "boolean") {
    return null;
  }

  const completed = obj["completed"];
  if (typeof completed !== "boolean") {
    return null;
  }

  const updatedAt = obj["updatedAt"];
  if (typeof updatedAt !== "number" || !Number.isFinite(updatedAt) || updatedAt < 0) {
    return null;
  }

  return {
    slug: obj["slug"],
    values,
    cornerNotes,
    centerNotes,
    elapsedSeconds,
    hintsUsed,
    mistakesCount,
    mistakeMode,
    autoCleanNotes,
    completed,
    updatedAt,
  };
}

/**
 * Removes any saved {@link PlayProgressRecord} for `slug` from `storage`
 * (defaulting to `globalThis.localStorage`), silently ignoring storage errors.
 *
 * @param slug - Unique puzzle slug to clear.
 * @param storage - Optional storage implementation with `removeItem`.
 */
export function clearPlayProgress(slug: string, storage?: Pick<Storage, "removeItem">): void {
  const target = storage ?? getDefaultStorage();
  if (target === null) {
    return;
  }

  try {
    target.removeItem(playStorageKey(slug));
  } catch {
    // Ignore storage removal errors (e.g. private browsing restrictions).
  }
}
