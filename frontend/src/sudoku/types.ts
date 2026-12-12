/**
 * Shared TypeScript domain types for Classic and Killer Sudoku board state,
 * cage geometry, presets, and human-logic walkthrough steps.
 *
 * All payload shapes match the JSON serialization schemas of
 * `sudoku_engine.models` and the Django `/solve/` and `/hints/` endpoints.
 */

/** Side length of a standard 9x9 Sudoku board. */
export const BOARD_SIZE = 9;

/** Side length of a standard 3x3 Sudoku box. */
export const BOX_SIZE = 3;

/** Total number of cells on a standard 9x9 Sudoku board. */
export const CELL_COUNT = 81;

/** Required sum of all 81 digits on a valid 9x9 Sudoku board (`9 * 45`). */
export const FULL_BOARD_SUM = 405;

/** Supported Sudoku rule variants. */
export type PuzzleVariant = "classic" | "killer";

/** Supported Sudoku variant rule modifiers (composable with Classic and Killer). */
export type VariantModifier = "diagonal" | "anti_knight" | "anti_king";

/** Active pencil-mark entry mode for empty cells. */
export type PencilMode = "none" | "corner" | "center";

/** Provenance of a cell's current value on the interactive board. */
export type CellOrigin = "empty" | "given" | "user" | "solved";

/** Zero-indexed row and column coordinate on a 9x9 Sudoku board. */
export interface CellCoord {
  /** Zero-indexed row in `0..8`. */
  readonly row: number;
  /** Zero-indexed column in `0..8`. */
  readonly col: number;
}

/** Immutable Killer Sudoku cage grouping contiguous cells with a target sum. */
export interface KillerCage {
  /** Unique positive identifier assigned to the cage within a board session. */
  readonly id: number;
  /** Sorted coordinates belonging to this cage. */
  readonly cells: readonly CellCoord[];
  /** Required sum of distinct digits placed within `cells`. */
  readonly targetSum: number;
}

/** Per-edge border visibility flags for rendering dashed Killer cage outlines. */
export interface CageBorderFlags {
  /** `true` when the cell above is outside this cage (or at row 0). */
  readonly top: boolean;
  /** `true` when the cell to the right is outside this cage (or at col 8). */
  readonly right: boolean;
  /** `true` when the cell below is outside this cage (or at row 8). */
  readonly bottom: boolean;
  /** `true` when the cell to the left is outside this cage (or at col 0). */
  readonly left: boolean;
}

/** Real-time integrity summary for the board's Killer cage partition. */
export interface CageIntegritySummary {
  /** Number of unique cells currently assigned to at least one cage. */
  readonly cellsAssigned: number;
  /** Aggregate sum of `targetSum` across all defined cages. */
  readonly totalSum: number;
  /** `true` when cages form a non-overlapping full partition of all 81 cells. */
  readonly isFullCoverage: boolean;
  /** `true` when `totalSum` equals 405 (`9 * 45`). */
  readonly isSum405: boolean;
  /** Sorted IDs of cages currently containing duplicate non-zero digits. */
  readonly duplicateCageIds: readonly number[];
}

/** Serialized cage definition inside a preset puzzle payload. */
export interface PresetCagePayload {
  /** Zero-indexed `[row, col]` coordinate pairs belonging to the cage. */
  readonly cells: readonly (readonly [number, number])[];
  /** Required sum of distinct digits in the cage. */
  readonly target_sum: number;
}

/** Curated preset puzzle definition matching Django's preset JSON schema. */
export interface PresetPuzzle {
  /** Unique slug or identifier for the preset puzzle. */
  readonly id: string;
  /** Human-readable display title of the preset puzzle. */
  readonly name: string;
  /** Rule variant (`"classic"` or `"killer"`). */
  readonly variant: PuzzleVariant;
  /** Difficulty tier label (for example, `"easy"`, `"medium"`, `"hard"`). */
  readonly difficulty: string;
  /** 81-character grid string using `'0'` or `'.'` for empty cells. */
  readonly grid: string;
  /** Killer cage definitions (empty array for Classic presets). */
  readonly cages: readonly PresetCagePayload[];
  /** Optional variant rule modifiers (for example, `["diagonal", "anti_knight"]`). */
  readonly modifiers?: readonly VariantModifier[];
}

/** OCR extraction result payload embedded in `#ocr-payload-data` inside `#ocr_result`. */
export interface OcrExtractionPayload {
  /** 81-character extracted grid string using `'0'` or `'.'` for empty cells. */
  readonly grid: string;
  /** Per-cell OCR confidence scores in `0..1` (length 81). */
  readonly confidences: readonly number[];
  /** Flat cell indices (`0..80`) flagged as low-confidence requiring human review. */
  readonly low_confidence_cells: readonly number[];
  /** OCR job status (for example, `"succeeded"` or `"failed"`). */
  readonly status: string;
  /** Optional error message when extraction failed. */
  readonly error_message?: string;
}

/** Single deduced digit placement within a serialized solve step. */
export interface SolveStepPlacement {
  /** Zero-indexed row in `0..8`. */
  readonly row: number;
  /** Zero-indexed column in `0..8`. */
  readonly col: number;
  /** Deduced digit in `1..9`. */
  readonly digit: number;
}

/** Candidate digit eliminations for a single cell within a serialized solve step. */
export interface SolveStepElimination {
  /** Zero-indexed row in `0..8`. */
  readonly row: number;
  /** Zero-indexed column in `0..8`. */
  readonly col: number;
  /** Candidate digits in `1..9` eliminated from this cell. */
  readonly digits: readonly number[];
}

/** Serialized human-style logical deduction step returned by `/hints/`. */
export interface SolveStepPayload {
  /** Technique identifier matching `sudoku_engine.models.TechniqueName`. */
  readonly technique: string;
  /** Numeric difficulty contribution for this step. */
  readonly difficulty_weight: number;
  /** Digit placements deduced in this step. */
  readonly placements: readonly SolveStepPlacement[];
  /** Candidate eliminations deduced in this step. */
  readonly eliminations: readonly SolveStepElimination[];
  /** Zero-indexed `[row, col]` coordinates to highlight visually. */
  readonly highlight_cells: readonly (readonly [number, number])[];
  /** Zero-based cage indices to highlight visually. */
  readonly highlight_cages: readonly number[];
  /** Human-readable explanation of the logical deduction. */
  readonly explanation: string;
}
