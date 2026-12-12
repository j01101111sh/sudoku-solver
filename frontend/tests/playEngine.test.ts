/**
 * Vitest unit tests for the pure TypeScript Play Mode engine (`src/sudoku/playEngine.ts`),
 * covering Classic & Killer auto-candidates, peer pencil-mark pruning, mistake modes,
 * victory detection, elapsed time formatting, and resilient `localStorage` persistence.
 */

import { describe, expect, it } from "vitest";
import {
  clearPlayProgress,
  computeAutoCandidates,
  formatElapsedTime,
  isEntryMistake,
  isVictoryState,
  loadPlayProgress,
  playStorageKey,
  prunePeerPencilMarks,
  savePlayProgress,
  type PlayProgressRecord,
} from "../src/sudoku/playEngine";
import type { KillerCage } from "../src/sudoku/types";

/** Valid complete 81-character Classic Sudoku solution used across test fixtures. */
const VALID_SOLUTION_81 =
  "534678912" +
  "672195348" +
  "198342567" +
  "859761423" +
  "426853791" +
  "713924856" +
  "961537284" +
  "287419635" +
  "345286179";

/**
 * Converts an 81-character digit string into an 81-element number array.
 *
 * @param grid - 81-character grid string containing `'0'`-`'9'`.
 * @returns 81-element array of integers in `0..9`.
 */
function gridToValues(grid: string): number[] {
  return Array.from(grid, (ch) => Number(ch));
}

/**
 * Creates a fresh 81-element array of zeros representing an empty Sudoku board.
 *
 * @returns 81-element zero-filled array.
 */
function createEmptyValues(): number[] {
  return Array.from({ length: 81 }, () => 0);
}

/**
 * Creates a fresh 81-element array of empty `Set<number>` pencil-mark buckets.
 *
 * @returns 81-element array of empty digit sets.
 */
function createEmptyNotes(): Set<number>[] {
  return Array.from({ length: 81 }, () => new Set<number>());
}

/**
 * Builds an in-memory `Storage`-compatible stub for deterministic persistence tests.
 *
 * @returns Minimal in-memory storage implementing `getItem`, `setItem`, and `removeItem`.
 */
function createMemoryStorage(): Pick<Storage, "getItem" | "setItem" | "removeItem"> & {
  readonly store: Map<string, string>;
} {
  const store = new Map<string, string>();
  return {
    store,
    getItem(key: string): string | null {
      return store.get(key) ?? null;
    },
    setItem(key: string, value: string): void {
      store.set(key, value);
    },
    removeItem(key: string): void {
      store.delete(key);
    },
  };
}

/**
 * Builds a valid {@link PlayProgressRecord} fixture with optional field overrides.
 *
 * @param overrides - Partial record fields to override on the default fixture.
 * @returns Complete valid {@link PlayProgressRecord}.
 */
function createSampleProgress(
  overrides: Partial<PlayProgressRecord> = {},
): PlayProgressRecord {
  return {
    slug: "daily-2026-12-11",
    values: createEmptyValues(),
    cornerNotes: Array.from({ length: 81 }, () => []),
    centerNotes: Array.from({ length: 81 }, () => []),
    elapsedSeconds: 249,
    hintsUsed: 1,
    mistakesCount: 2,
    mistakeMode: "conflicts",
    autoCleanNotes: true,
    completed: false,
    updatedAt: 1_797_000_000_000,
    ...overrides,
  };
}

describe("computeAutoCandidates", () => {
  it("returns digits 1..9 for every empty cell on an empty Classic board", () => {
    const candidates = computeAutoCandidates(createEmptyValues(), [], "classic");
    expect(candidates.size).toBe(81);
    expect(candidates.get(0)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(candidates.get(80)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
  });

  it("excludes row, column, and 3x3 box digits and omits filled cells in Classic mode", () => {
    const values = createEmptyValues();
    values[0] = 5; // (0,0) - box 0, row 0, col 0
    values[4] = 3; // (0,4) - row 0
    values[27] = 7; // (3,0) - col 0
    values[10] = 9; // (1,1) - box 0

    const candidates = computeAutoCandidates(values, [], "classic");
    expect(candidates.has(0)).toBe(false);
    expect(candidates.has(4)).toBe(false);
    expect(candidates.has(27)).toBe(false);
    expect(candidates.has(10)).toBe(false);

    // Cell (0,1) = index 1 sees 5 (row/box), 3 (row), 9 (box) -> excludes 3, 5, 9
    expect(candidates.get(1)).toEqual([1, 2, 4, 6, 7, 8]);
    // Cell (1,0) = index 9 sees 5 (col/box), 7 (col), 9 (box) -> excludes 5, 7, 9
    expect(candidates.get(9)).toEqual([1, 2, 3, 4, 6, 8]);
  });

  it("restricts Killer candidates by remaining cage combinations and placed cage digits", () => {
    const values = createEmptyValues();
    // Cage 1: 2-cell sum 17 at (0,0)-(0,1) -> only {8, 9}
    // Cage 2: 3-cell sum 10 at (1,0)-(1,1)-(1,2) with 1 placed at (1,0) -> remaining 2 cells sum to 9 excl {1} -> {2,3,4,5,6,7}
    const cages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 0, col: 0 },
          { row: 0, col: 1 },
        ],
        targetSum: 17,
      },
      {
        id: 2,
        cells: [
          { row: 1, col: 0 },
          { row: 1, col: 1 },
          { row: 1, col: 2 },
        ],
        targetSum: 10,
      },
    ];
    values[9] = 1; // (1,0)
    values[8] = 8; // (0,8) eliminates 8 from row 0

    const candidates = computeAutoCandidates(values, cages, "killer");

    // (0,0) and (0,1) can only be {8, 9} by cage sum 17, and 8 is used in row 0 -> [9]
    expect(candidates.get(0)).toEqual([9]);
    expect(candidates.get(1)).toEqual([9]);

    // (1,1) = index 10: cage allows {2,3,4,5,6,7} (excludes 1 already in cage, plus 8 and 9)
    expect(candidates.get(10)).toEqual([2, 3, 4, 5, 6, 7]);
    expect(candidates.get(11)).toEqual([2, 3, 4, 5, 6, 7]);

    // Unassigned cell (8,8) = index 80 still gets standard Classic candidates (8 is in col 8)
    expect(candidates.get(80)).toEqual([1, 2, 3, 4, 5, 6, 7, 9]);
  });

  it("returns empty candidates when a Killer cage has an impossible remaining sum or duplicate", () => {
    const values = createEmptyValues();
    const cages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 0, col: 0 },
          { row: 0, col: 1 },
        ],
        targetSum: 5,
      },
      {
        id: 2,
        cells: [
          { row: 2, col: 0 },
          { row: 2, col: 1 },
          { row: 2, col: 2 },
        ],
        targetSum: 12,
      },
    ];
    values[0] = 7; // Exceeds targetSum 5 -> remainingSum = -2
    values[18] = 4; // (2,0)
    values[19] = 4; // (2,1) duplicate in cage 2

    const candidates = computeAutoCandidates(values, cages, "killer");
    expect(candidates.get(1)).toEqual([]);
    expect(candidates.get(20)).toEqual([]);
  });
});

describe("prunePeerPencilMarks", () => {
  it("prunes digit from row, column, 3x3 box, and Killer cage peers without mutating inputs", () => {
    const cornerNotes = createEmptyNotes();
    const centerNotes = createEmptyNotes();

    // Target cell (0,0) = index 0
    cornerNotes[0]?.add(5).add(6);
    centerNotes[0]?.add(5).add(7);

    // Row peer (0,5) = index 5
    cornerNotes[5]?.add(5).add(2);
    // Col peer (6,0) = index 54
    centerNotes[54]?.add(5).add(3);
    // Box peer (2,2) = index 20
    cornerNotes[20]?.add(5).add(4);
    centerNotes[20]?.add(5).add(8);
    // Killer cage peer outside row/col/box: e.g. cell (3,3) = index 30 in a cage with (0,0)
    cornerNotes[30]?.add(5).add(9);
    centerNotes[30]?.add(5).add(1);
    // Unrelated cell (8,8) = index 80
    cornerNotes[80]?.add(5).add(2);
    centerNotes[80]?.add(5).add(3);

    const cages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 0, col: 0 },
          { row: 3, col: 3 },
        ],
        targetSum: 14,
      },
    ];

    const result = prunePeerPencilMarks(0, 5, cages, cornerNotes, centerNotes);

    // Self is untouched
    expect(Array.from(result.cornerNotes[0] ?? [])).toEqual([5, 6]);
    expect(Array.from(result.centerNotes[0] ?? [])).toEqual([5, 7]);

    // Row, col, box, and cage peers have 5 removed
    expect(Array.from(result.cornerNotes[5] ?? [])).toEqual([2]);
    expect(Array.from(result.centerNotes[54] ?? [])).toEqual([3]);
    expect(Array.from(result.cornerNotes[20] ?? [])).toEqual([4]);
    expect(Array.from(result.centerNotes[20] ?? [])).toEqual([8]);
    expect(Array.from(result.cornerNotes[30] ?? [])).toEqual([9]);
    expect(Array.from(result.centerNotes[30] ?? [])).toEqual([1]);

    // Non-peer is untouched
    expect(Array.from(result.cornerNotes[80] ?? [])).toEqual([5, 2]);
    expect(Array.from(result.centerNotes[80] ?? [])).toEqual([5, 3]);

    // Original inputs were not mutated and returned Sets are fresh instances
    expect(cornerNotes[5]?.has(5)).toBe(true);
    expect(centerNotes[54]?.has(5)).toBe(true);
    expect(result.cornerNotes[80]).not.toBe(cornerNotes[80]);
    expect(result.centerNotes[80]).not.toBe(centerNotes[80]);
  });

  it("returns fresh cloned note sets unchanged for out-of-range index or digit", () => {
    const cornerNotes = createEmptyNotes();
    const centerNotes = createEmptyNotes();
    cornerNotes[1]?.add(4);

    const invalidDigitResult = prunePeerPencilMarks(0, 0, [], cornerNotes, centerNotes);
    expect(invalidDigitResult.cornerNotes[1]?.has(4)).toBe(true);
    expect(invalidDigitResult.cornerNotes[1]).not.toBe(cornerNotes[1]);

    const invalidIndexResult = prunePeerPencilMarks(99, 4, [], cornerNotes, centerNotes);
    expect(invalidIndexResult.cornerNotes[1]?.has(4)).toBe(true);
  });
});

describe("isEntryMistake", () => {
  it("always returns false in 'off' mode", () => {
    const values = createEmptyValues();
    values[1] = 5;
    expect(isEntryMistake(0, 5, values, [], VALID_SOLUTION_81, "off")).toBe(false);
    expect(isEntryMistake(0, 9, values, [], VALID_SOLUTION_81, "off")).toBe(false);
  });

  it("detects row, column, 3x3 box, and Killer cage conflicts in 'conflicts' mode", () => {
    const values = createEmptyValues();
    values[5] = 4; // row 0
    values[27] = 6; // col 0
    values[10] = 8; // box 0

    // Row, col, and box duplicates
    expect(isEntryMistake(0, 4, values, [], null, "conflicts")).toBe(true);
    expect(isEntryMistake(0, 6, values, [], null, "conflicts")).toBe(true);
    expect(isEntryMistake(0, 8, values, [], null, "conflicts")).toBe(true);
    // Clean digit
    expect(isEntryMistake(0, 5, values, [], null, "conflicts")).toBe(false);

    // Killer cage duplicate, sum overflow, and completed sum mismatch
    const killerValues = createEmptyValues();
    const cages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 4, col: 4 },
          { row: 4, col: 5 },
        ],
        targetSum: 10,
      },
    ];
    killerValues[40] = 6; // (4,4)
    expect(isEntryMistake(41, 6, killerValues, cages, null, "conflicts")).toBe(true); // cage duplicate + overflow
    expect(isEntryMistake(41, 5, killerValues, cages, null, "conflicts")).toBe(true); // 6 + 5 = 11 > 10
    expect(isEntryMistake(41, 3, killerValues, cages, null, "conflicts")).toBe(true); // full cage 6 + 3 = 9 != 10
    expect(isEntryMistake(41, 4, killerValues, cages, null, "conflicts")).toBe(false); // 6 + 4 = 10 valid
  });

  it("checks against solution81 in 'solution' mode and falls back to 'conflicts' when null", () => {
    const values = createEmptyValues();
    // VALID_SOLUTION_81[0] is '5'
    expect(isEntryMistake(0, 5, values, [], VALID_SOLUTION_81, "solution")).toBe(false);
    expect(isEntryMistake(0, 9, values, [], VALID_SOLUTION_81, "solution")).toBe(true);

    // Fallback to conflicts when solution81 is null
    values[1] = 7;
    expect(isEntryMistake(0, 7, values, [], null, "solution")).toBe(true);
    expect(isEntryMistake(0, 9, values, [], null, "solution")).toBe(false);
  });

  it("returns false for clearing (digit 0) or invalid cell index", () => {
    expect(isEntryMistake(0, 0, createEmptyValues(), [], VALID_SOLUTION_81, "solution")).toBe(
      false,
    );
    expect(isEntryMistake(-1, 5, createEmptyValues(), [], VALID_SOLUTION_81, "conflicts")).toBe(
      false,
    );
  });
});

describe("isVictoryState", () => {
  it("returns true for a valid completed Classic board with or without solution81", () => {
    const values = gridToValues(VALID_SOLUTION_81);
    expect(isVictoryState(values, null, [], "classic")).toBe(true);
    expect(isVictoryState(values, VALID_SOLUTION_81, [], "classic")).toBe(true);
  });

  it("returns false when the board is incomplete or has wrong length", () => {
    const incomplete = gridToValues(VALID_SOLUTION_81);
    incomplete[40] = 0;
    expect(isVictoryState(incomplete, VALID_SOLUTION_81, [], "classic")).toBe(false);
    expect(isVictoryState(incomplete.slice(0, 80), null, [], "classic")).toBe(false);
  });

  it("returns false when the board mismatches solution81 or violates row/col/box uniqueness", () => {
    const values = gridToValues(VALID_SOLUTION_81);
    const mismatchedSolution = "9" + VALID_SOLUTION_81.slice(1);
    expect(isVictoryState(values, mismatchedSolution, [], "classic")).toBe(false);

    // Swap two cells in row 0 to keep row valid while breaking column & box uniqueness
    const broken = [...values];
    const tmp = broken[0] ?? 0;
    broken[0] = broken[3] ?? 0;
    broken[3] = tmp;
    expect(isVictoryState(broken, null, [], "classic")).toBe(false);
  });

  it("verifies Killer cage sums and distinctness in 'killer' mode", () => {
    const values = gridToValues(VALID_SOLUTION_81);
    // (0,0)=5, (0,1)=3 -> sum 8; (0,2)=4, (1,2)=2 -> sum 6
    const validCages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 0, col: 0 },
          { row: 0, col: 1 },
        ],
        targetSum: 8,
      },
      {
        id: 2,
        cells: [
          { row: 0, col: 2 },
          { row: 1, col: 2 },
        ],
        targetSum: 6,
      },
    ];
    expect(isVictoryState(values, VALID_SOLUTION_81, validCages, "killer")).toBe(true);

    const badSumCages: KillerCage[] = [
      {
        id: 1,
        cells: [
          { row: 0, col: 0 },
          { row: 0, col: 1 },
        ],
        targetSum: 9, // Actual is 5 + 3 = 8
      },
    ];
    expect(isVictoryState(values, VALID_SOLUTION_81, badSumCages, "killer")).toBe(false);
    // In classic mode, cages are ignored
    expect(isVictoryState(values, VALID_SOLUTION_81, badSumCages, "classic")).toBe(true);
  });
});

describe("formatElapsedTime", () => {
  it("formats sub-hour durations as MM:SS and hour-plus durations as H:MM:SS", () => {
    expect(formatElapsedTime(0)).toBe("00:00");
    expect(formatElapsedTime(9)).toBe("00:09");
    expect(formatElapsedTime(249)).toBe("04:09");
    expect(formatElapsedTime(3599)).toBe("59:59");
    expect(formatElapsedTime(3600)).toBe("1:00:00");
    expect(formatElapsedTime(3725)).toBe("1:02:05");
    expect(formatElapsedTime(36_615)).toBe("10:10:15");
  });

  it("clamps negative, fractional, NaN, and non-finite inputs safely", () => {
    expect(formatElapsedTime(249.9)).toBe("04:09");
    expect(formatElapsedTime(-42)).toBe("00:00");
    expect(formatElapsedTime(Number.NaN)).toBe("00:00");
    expect(formatElapsedTime(Number.POSITIVE_INFINITY)).toBe("00:00");
  });
});

describe("Play progress storage helpers", () => {
  it("builds versioned storage keys and round-trips valid progress records", () => {
    expect(playStorageKey("classic-easy-1")).toBe("sudoku:play:v1:classic-easy-1");

    const storage = createMemoryStorage();
    const record = createSampleProgress({
      slug: "classic-easy-1",
      elapsedSeconds: 412,
      hintsUsed: 2,
      mistakesCount: 1,
      mistakeMode: "solution",
      autoCleanNotes: false,
      completed: true,
    });

    expect(savePlayProgress(record, storage)).toBe(true);
    expect(loadPlayProgress("classic-easy-1", storage)).toEqual(record);

    clearPlayProgress("classic-easy-1", storage);
    expect(loadPlayProgress("classic-easy-1", storage)).toBeNull();
  });

  it("returns null for missing keys, corrupt JSON, or schema violations", () => {
    const storage = createMemoryStorage();
    expect(loadPlayProgress("missing-slug", storage)).toBeNull();

    // Corrupt JSON
    storage.setItem(playStorageKey("corrupt"), "{not-valid-json");
    expect(loadPlayProgress("corrupt", storage)).toBeNull();

    // Mismatched slug
    const wrongSlug = createSampleProgress({ slug: "other-slug" });
    storage.setItem(playStorageKey("expected-slug"), JSON.stringify(wrongSlug));
    expect(loadPlayProgress("expected-slug", storage)).toBeNull();

    // Wrong values length
    const badValues = createSampleProgress({ slug: "bad-len", values: [1, 2, 3] });
    storage.setItem(playStorageKey("bad-len"), JSON.stringify(badValues));
    expect(loadPlayProgress("bad-len", storage)).toBeNull();

    // Invalid mistakeMode
    const badMode = { ...createSampleProgress({ slug: "bad-mode" }), mistakeMode: "strict" };
    storage.setItem(playStorageKey("bad-mode"), JSON.stringify(badMode));
    expect(loadPlayProgress("bad-mode", storage)).toBeNull();

    // Invalid note digit (0 is not allowed in pencil marks)
    const badNotes = Array.from({ length: 81 }, () => [] as number[]);
    badNotes[0] = [0, 5];
    const badNotesRecord = createSampleProgress({ slug: "bad-notes", cornerNotes: badNotes });
    storage.setItem(playStorageKey("bad-notes"), JSON.stringify(badNotesRecord));
    expect(loadPlayProgress("bad-notes", storage)).toBeNull();
  });

  it("gracefully catches storage quota and security exceptions", () => {
    const throwingStorage: Pick<Storage, "getItem" | "setItem" | "removeItem"> = {
      getItem(): string | null {
        throw new Error("SecurityError");
      },
      setItem(): void {
        throw new Error("QuotaExceededError");
      },
      removeItem(): void {
        throw new Error("SecurityError");
      },
    };

    expect(savePlayProgress(createSampleProgress(), throwingStorage)).toBe(false);
    expect(loadPlayProgress("daily-2026-12-11", throwingStorage)).toBeNull();
    expect(() => clearPlayProgress("daily-2026-12-11", throwingStorage)).not.toThrow();
  });
});
