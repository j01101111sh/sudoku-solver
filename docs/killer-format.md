# Killer Sudoku JSON Schema & Interop Formats

This document specifies the canonical **v1 JSON schema** for Classic and Killer Sudoku puzzles used by `sudoku_engine`, the `sudoku-solve` CLI, Django persistence (`puzzles.models.Puzzle`), and the `/api/v1/` REST API, along with validation invariants, canonical SHA-256 hashing, and supported community import/export formats.

## 1. Canonical Killer JSON Schema (v1)

A canonical Killer Sudoku JSON document is a UTF-8 JSON object (maximum import size: `MAX_IMPORT_TEXT_BYTES = 65536` bytes / 64 KiB):

```json
{
  "variant": "killer",
  "grid": "000000000000000000000000000000000000000000000000000000000000000000000000000000000",
  "cages": [
    {
      "cells": [[0, 0], [0, 1]],
      "target_sum": 11
    },
    {
      "cells": [[0, 2], [1, 2]],
      "target_sum": 9
    }
  ],
  "modifiers": ["diagonal", "anti_knight"],
  "require_full_cage_coverage": true
}
```

### Field Reference

| Field | Type | Required | Default | Description |
| --- | --- | --- | --- | --- |
| `variant` | `"classic" \| "killer"` | No (recommended) | `"classic"` in `SudokuPuzzle.from_dict`; `"killer"` in `parse_killer_json` / `--killer` | Rule variant. Classic puzzles must not define cages. |
| `grid` | `string \| int[81] \| int[9][9] \| object[9][9]` | Required for Classic; optional for Killer | 81 zeros (`"0" * 81`) for Killer | Row-major 9×9 givens. `0` or `.` represents an empty cell; `1..9` represent given clues. |
| `cages` | `KillerCage[]` | Required for Killer | `[]` | Array of cage objects. Each cage has `cells` (list of 0-indexed `[row, col]` pairs in `0..8`) and `target_sum` (integer in `1..45`). |
| `modifiers` | `string[]` | No | `[]` | Optional composable rule modifiers from `VariantModifier`: `"diagonal"`, `"anti_knight"`, `"anti_king"`. |
| `require_full_cage_coverage` | `boolean` | No | `true` | When `true` on Killer puzzles, cages must partition all 81 cells and their `target_sum` values must sum to `405`. |

### Composable Variant Modifiers (`sudoku_engine.constraints`)

Modifiers can be combined in any subset on either Classic or Killer puzzles:

- **`diagonal`** (`DiagonalConstraint` / X-Sudoku): Enforces uniqueness of digits `1..9` on both the main diagonal (`R1C1`..`R9C9`) and anti-diagonal (`R1C9`..`R9C1`), adding 2 extra 9-cell uniqueness houses (29 houses total).
- **`anti_knight`** (`AntiKnightConstraint`): No two cells a chess knight's move apart (`(±2, ±1)` or `(±1, ±2)`) may contain the same digit.
- **`anti_king`** (`AntiKingConstraint`): No two cells a chess king's move apart (including diagonally adjacent cells) may contain the same digit.

## 2. Validation Rules (`sudoku_engine.validation`)

All puzzles are validated by `validate_puzzle(puzzle)` / `assert_valid_puzzle(puzzle)` before solving or persisting:

### Grid & Classic Invariants
1. `grid` must contain exactly **81** integers in `0..9` (booleans rejected).
2. Non-zero givens must contain **no duplicate digits** within any row (1–9), column (1–9), or 3×3 box (1–9).
3. Classic puzzles (`variant == "classic"`) must have an empty `cages` list.
4. Every active modifier validates givens against its constraint (`DiagonalConstraint`, `AntiKnightConstraint`, `AntiKingConstraint`).

### Killer Cage Invariants
1. Killer puzzles must define **at least one cage**.
2. Each cage must contain between **1 and 9** cells (`1 <= size <= 9`) with **no duplicate coordinates** inside the cage.
3. Cells within each cage must form a **single orthogonally connected component** (4-neighbor up/down/left/right BFS via `are_cells_contiguous`).
4. Cages must **not overlap** — every cell coordinate may belong to at most one cage.
5. Each cage's `target_sum` must be a strict integer within the feasible distinct-digit sum bounds for its size:

| Cage Size | `MIN_CAGE_SUM` | `MAX_CAGE_SUM` |
| --- | --- | --- |
| 1 | 1 | 9 |
| 2 | 3 | 17 |
| 3 | 6 | 24 |
| 4 | 10 | 30 |
| 5 | 15 | 35 |
| 6 | 21 | 39 |
| 7 | 28 | 42 |
| 8 | 36 | 44 |
| 9 | 45 | 45 |

6. Given digits placed inside a cage must be **distinct**, their sum must not exceed `target_sum`, a completely filled cage must sum **exactly** to `target_sum`, and a partially filled cage must admit at least one valid distinct-digit combination matching `size` and `target_sum`.
7. When `require_full_cage_coverage` is `true`:
   - All **81 cells** must be covered by cages (`0` uncovered cells).
   - The sum of all cage `target_sum` values must equal **`405`** (`FULL_BOARD_SUM = 9 × 45`).

## 3. Canonical SHA-256 Hashing

`canonical_puzzle_hash(puzzle)` (also available via `puzzle.canonical_hash()`) produces a deterministic 64-character lowercase hexadecimal SHA-256 digest used for PostgreSQL deduplication and Redis solution caching:

1. Normalize each cage via `cage.normalized()`, sorting its `cells` ascending by `(row, col)`.
2. Sort all normalized cages by `(cage.cells, cage.target_sum)`.
3. Build the canonical payload dictionary:
   ```json
   {
     "cages": [
       {"cells": [[0, 0], [0, 1]], "target_sum": 11}
     ],
     "grid": [0, 0, "... 81 ints ..."],
     "variant": "killer"
   }
   ```
   If `puzzle.modifiers` is non-empty, include `"modifiers"` as a sorted list of modifier value strings (e.g. `["anti_knight", "diagonal"]`). When `modifiers` is empty, the key is omitted so Classic/Killer hashes remain backward-compatible.
4. Serialize with `json.dumps(payload, sort_keys=True, separators=(",", ":"))` and hash the UTF-8 bytes with `hashlib.sha256(...).hexdigest()`.

Two logically identical puzzles with reordered cages or reordered cells within cages always produce the exact same `canonical_hash`.

## 4. Community Import & Export Formats (`sudoku_engine.io`)

`parse_puzzle_text(raw)` auto-detects JSON (first non-whitespace character `{` → `parse_killer_json`) vs. text grids (`parse_classic_string`).

### 81-Character String & SDM (Single-Line)
- **Import (`parse_classic_string`)**: Accepts compact 81-character strings using `0-9` and `.` (matching `.sdm` single-line puzzle strings), whitespace-formatted 9×9 grids, and ASCII box-art grids using `|`, `+`, `-`, and `_` separators. Any stray character raises `PuzzleValidationError` with exact line and column numbers.
- **Export (`export_classic_string`)**: Emits a compact row-major 81-character string using `'0'` for empty cells.

### SDK Multi-Line Grid
- Standard `.sdk` body lines (9 lines of 9 characters using `.` or `0` for blanks) are accepted directly by `parse_classic_string`.
- If an `.sdk` file contains `#` metadata comment headers (e.g. `#A Author`), strip `#`-prefixed header lines before importing.

### F-Puzzles, SudokuPad & Hodoku Killer JSON
`parse_killer_json(raw)` natively accepts both the canonical v1 schema and community F-Puzzles / SudokuPad / Hodoku JSON conventions:

- **Cage array key**: Accepts either `cages` or `killercages` (specifying both is rejected).
- **Cage sum key**: Accepts `target_sum`, `sum`, or `value` as either an integer or a numeric string (e.g. `"15"`). Conflicting keys in the same cage are rejected.
- **Cell coordinate formats**:
  - 1-indexed `"R1C1"`..`"R9C9"` strings (case-insensitive, e.g. `"r1c2"`).
  - 0-indexed `[row, col]` integer pairs.
  - 0-indexed `{"row": r, "col": c}` objects.
- **Grid formats**:
  - 81-character string (`0-9` and `.`).
  - Flat 81-integer array.
  - Nested 9×9 integer array.
  - F-Puzzles 9×9 array of cell objects (`{"value": 5, "given": true}`; cells with `given: false` or omitted value are treated as empty `0`).
- **Board size**: Optional `"size": 9` is accepted; any other size is rejected.
- **Export (`export_killer_json`)**: Always emits normalized canonical v1 JSON with sorted cell coordinates, sorted cages, 81-character `grid`, and `require_full_cage_coverage`.
