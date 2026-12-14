# End-User & Accessibility Guide

Welcome to the **Sudoku & Killer Sudoku Solver** web platform. This guide covers every interactive feature in the web application—from entering and solving Classic or Killer puzzles with step-by-step explanations to importing photos via OCR, playing daily challenges, printing puzzle sheets, and navigating the entire workspace with a keyboard or screen reader.

---

## Table of Contents

1. [Solver Workspace (`/solver/`)](#1-solver-workspace-solver)
2. [Killer Sudoku Cage Editor & Combination Calculator (`/tools/killer-combinations/`)](#2-killer-sudoku-cage-editor--combination-calculator-toolskiller-combinations)
3. [Play Mode, Sharing & Printing (`/play/`, `/p/<slug>/`, `/p/<slug>/print/`)](#3-play-mode-sharing--printing-play-pslug-pslugprint)
4. [Importing & Exporting Puzzles (Text, JSON & Photo OCR)](#4-importing--exporting-puzzles-text-json--photo-ocr)
5. [Daily Challenges & Optional Accounts (`/daily/`, `/account/register/`)](#5-daily-challenges--optional-accounts-daily-accountregister)
6. [Keyboard Shortcuts & Screen-Reader Accessibility Reference (WCAG 2.2 AA)](#6-keyboard-shortcuts--screen-reader-accessibility-reference-wcag-22-aa)

---

## 1. Solver Workspace (`/solver/`)

Open **`/solver/`** (or click **Solver** in the top navigation bar) to enter, analyze, and solve 9×9 Sudoku puzzles.

### Modes, Variants & Sample Presets

The workspace header provides three quick controls:

- **Workspace Mode (`Solver Mode` / `Play Mode`)**: Switch between **Solver Mode** (for entering givens, drawing cages, solving, and studying walkthroughs) and **Play Mode** (for timed play with mistake checking and progress saving).
- **Puzzle Variant (`Classic` / `Killer`)**:
  - **Classic**: Standard 9×9 Sudoku rules (rows, columns, and 3×3 boxes contain digits `1`–`9` without repetition).
  - **Killer**: Adds dashed Killer cages with target sums (`1`–`45`), distinct digits per cage, and reveals the **Killer Cage Editor** panel below the board.
- **Load sample puzzle…**: Choose a built-in Classic or Killer sample puzzle from the dropdown to explore the solver immediately.

### Entering Givens, Digits & Pencil Marks

- **Select cells**: Click or tap any cell, or move around the board with the arrow keys or `W`/`A`/`S`/`D`. To select multiple cells at once, drag across the board with a mouse/touch pointer, hold `Shift`/`Ctrl`/`Cmd` while clicking, or use `Shift+Arrow` / `Space` on the keyboard.
- **Enter digits**: Type `1`–`9` on your keyboard or tap the on-screen **1–9 Digit Keypad** below the board.
- **Clear cells**: Click **Clear Cell** or press `Backspace`, `Delete`, or `0` to clear all selected non-given cells (both values and pencil marks). Click **Clear Board** to reset the entire board.
- **Pencil Notes (Corner & Center)**: Click **Pencil Notes** or press **`P`** to cycle through three entry modes:
  1. **Pencil Notes** (off / normal digit entry)
  2. **Pencil: Corner** — places small candidate digits in a 3×3 grid inside empty cells (commonly used for Snyder notation).
  3. **Pencil: Center** — places centered candidate digits inside empty cells.
  Entering a digit in Corner or Center mode toggles that candidate on all selected empty cells.
- **Undo & Redo**: Click **Undo** / **Redo** (or press `Ctrl+Z` / `Cmd+Z` and `Ctrl+Shift+Z` / `Cmd+Shift+Z` or `Ctrl+Y` / `Cmd+Y`). The board maintains up to 200 undo history states.

### Composable Variant Modifiers

In the action card on the right, use the **Modifiers** checkboxes to layer extra constraints onto either **Classic** or **Killer** puzzles in any combination:

| Modifier | Rule Enforced | Visual Cue |
| --- | --- | --- |
| **Diagonal (X)** | Both the main diagonal (`R1C1`–`R9C9`) and anti-diagonal (`R1C9`–`R9C1`) must contain each digit `1`–`9` exactly once. | Subtle indigo shading along both diagonals. |
| **Anti-Knight** | No two cells a chess knight's move apart (`±2, ±1` or `±1, ±2`) may contain the same digit. | Real-time conflict highlighting on knight-move duplicates. |
| **Anti-King** | No two cells a chess king's move apart (including diagonally adjacent cells) may contain the same digit. | Real-time conflict highlighting on 8-neighbor duplicates. |

### Solving a Puzzle (`Solve Puzzle`)

Click **Solve Puzzle** to validate and solve the current board (including any Killer cages and active modifiers):

- Fast puzzles return immediately; harder puzzles automatically run on the background solver worker (`Solving in background…`) and poll `/jobs/<job_token>/status/` until finished.
- **Result statuses**:
  - **Unique Solution (`solved_unique`)**: Verified unique solution is applied directly to the board in emerald green, alongside the puzzle's 5-tier **Difficulty** (`Easy`, `Medium`, `Hard`, `Expert`, `Diabolical`) and numeric **Score**.
  - **Multiple Solutions (`solved_multiple`)**: Shows the first valid solution and displays a **Show Alternate Solution (2 / 2)** / **Show Primary Solution (1 / 2)** toggle button so you can compare two distinct solutions.
  - **Unsolvable (`unsolvable`)**: Alerts you that no valid solution satisfies the current clues and constraints.

### Progressive Hints (`Get Hint`)

Click **Get Hint** to request the next human-style logical deduction without spoiling the entire puzzle. Hints use **3-level progressive disclosure**:

1. **Level 1 · Nudge**: Displays the technique name badge (e.g., *Hidden Single*, *Rule of 45*, *X-Wing*) and a brief nudge pointing you toward the right region.
2. **Level 2 · Reveal Full Explanation**: Expand this collapsible section to read the complete logical reasoning while the board highlights the relevant cause cells (yellow), target cells (green), and eliminated cells (dashed rose outline).
3. **Level 3 · Apply Step**: Click **Apply Hint to Board** to commit the deduced placement(s) directly onto the grid.

### Step-by-Step Logical Walkthrough (`Step Walkthrough`)

Click **Step Walkthrough** to generate a full deterministic sequence of logical deductions from the current board state:

- Use **Previous** and **Next Step** to scrub backward and forward through every deduction (`Step X / N`).
- Each step updates the board snapshot non-destructively, highlights cause, target, and eliminated cells, and displays (and announces to screen readers) the full explanation for that step.

---

## 2. Killer Sudoku Cage Editor & Combination Calculator (`/tools/killer-combinations/`)

### Drawing & Editing Killer Cages

When the **Killer** variant is selected in the workspace, the **Killer Cage Editor** panel appears below the keypad and tracks live partition integrity:

- **Live Counters**: Displays **`Cells: X / 81`** and **`Sum: Y / 405`** (a complete 9×9 Killer board partitions all 81 cells with total cage sum `9 × 45 = 405`).
- **Creating a Cage (Mouse / Touch)**:
  1. Drag across 1 to 9 orthogonally adjacent cells (or hold `Shift`/`Ctrl`/`Cmd` and click cells).
  2. Type the target sum (`1`–`45`) into **Cage Sum (1–45)**.
  3. Click **Create Cage** (or press `Enter` inside the sum box).
- **Creating a Cage (Keyboard-Only)**: See [Keyboard-Only Killer Cage Creation](#keyboard-only-killer-cage-creation) below.
- **Editing & Utility Buttons**:
  - **Delete Cage**: Removes the cage containing the currently active cell.
  - **Auto-Fill Remaining**: Automatically wraps every unassigned cell in a 1-cell cage so you can quickly finish a partition.
  - **Clear Cages**: Removes all cages from the board.
- **Visual Clarity**: Adjacent cages automatically receive distinct shades from a colorblind-safe 4-color Okabe-Ito pastel palette, crisp dashed inner borders, and a monospace top-left sum badge on each cage's top-leftmost cell. If creating a new cage splits an existing cage into disconnected pieces, remnants are automatically split into valid contiguous cages.

### Killer Cage Combination Calculator

In Killer Sudoku, every cage's digits must be distinct and add up to its target sum, and every complete row, column, or 3×3 box sums to **45** (*Rule of 45*). The **Killer Cage Combination Calculator** helps you find every valid distinct-digit combination for any cage size (`1`–`9`) and sum (`1`–`45`).

You can use it in two places:

1. **In-Workspace Drawer (`/solver/` and `/play/`)**:
   - Expand the **Killer Cage Combination Calculator** drawer at the bottom of the right column.
   - Enter **Cage Size (1–9)** and **Target Sum (1–45)**, or check **Sync with selected Killer cage** to automatically fill the size, target sum, and any digits already placed in the active cage.
   - Click **`+1`..`+9`** chips to require specific digits, or **`-1`..`-9`** chips to exclude digits already eliminated by peers.
   - **Interactive Scratchpad**: Click any resulting combination chip (for example, `1 + 5 + 9`) to toggle a strike-through as you rule out possibilities.
2. **Standalone Tool (`/tools/killer-combinations/`)**:
   - Open **Killer Calculator** in the top navigation bar for a focused, bookmarkable calculator page that accepts comma-separated **Must Include Digits** (e.g., `1,4`) and **Must Exclude Digits** (e.g., `8,9`), plus URL query parameters (`?size=3&sum=15&include=1&exclude=9`).
   - Supports the same click-to-strike-through scratchpad behavior on every result chip.

---

## 3. Play Mode, Sharing & Printing (`/play/`, `/p/<slug>/`, `/p/<slug>/print/`)

### Playing Puzzles (`/play/`)

Navigate to **`/play/`** (or click **Play** in the header, or toggle **Play Mode** inside `/solver/`) to solve puzzles interactively:

- **Game Timer**: Counts elapsed time (`MM:SS`) automatically. Click **Pause** / **Resume** to control the timer; switching away from the browser tab automatically pauses the clock and saves your progress.
- **Mistake Checking (`Mistakes`)**:
  - **Highlight Conflicts** *(default)*: Flags any digit that violates row, column, 3×3 box, active variant modifier, or Killer cage rules.
  - **Check Against Solution**: Compares each entry directly against the verified solution and flags incorrect digits.
  - **Off**: Disables mistake highlighting for a pen-and-paper feel.
- **Note Helpers**:
  - **Auto-clean notes** *(checked by default)*: Automatically removes a placed digit from corner and center pencil marks in peer cells and cages.
  - **Auto-Candidates**: Populates all currently valid candidate digits into the corner pencil marks of empty cells.
- **New Game**: Select a difficulty (**Easy**, **Medium**, **Hard**, or **Expert**) and click **New Game** to load a freshly generated puzzle for the currently selected variant (**Classic** or **Killer**).
- **Local Progress Persistence**: For any puzzle with a slug (Play Mode, shared links, and Daily Challenges), your placed digits, pencil marks, timer, hint count, mistake count, and settings are automatically saved in browser `localStorage` so you can close the tab and resume later.
- **Victory Summary**: Completing all 81 cells validly stops the timer and opens the **Puzzle Solved!** modal showing your **Time**, **Hints**, and **Mistakes**.

### Sharing Puzzles via Short Slugs (`/p/<slug>/`)

1. In Solver or Play Mode, click **Share Link** in the action toolbar (`POST /share/`).
2. The platform generates a short, permanent URL at **`/p/<slug>/`**, copies the full link to your clipboard, displays the path beneath the toolbar, and reveals the **Print** link.
3. Anyone opening **`/p/<slug>/`** loads the exact puzzle (including Killer cages and variant modifiers) with OpenGraph preview metadata.

### Print-Friendly Layouts (`/p/<slug>/print/`)

Click **Print** on any shared or saved puzzle (or visit **`/p/<slug>/print/`** directly) to open the dedicated print sheet:

- Formatted for crisp black-and-white **Letter** or **A4** printing (`12 mm` page margins, high-contrast 3×3 box dividers, dashed Killer cage outlines, and top-left cage sum labels; navigation bars and toolbars are automatically hidden by `@media print`).
- Displays the puzzle variant, difficulty, short slug, and clue/cage counts in the sheet header.
- Click **Include Solution Page** (`/p/<slug>/print/?solution=1`) to append the completed solution on a second page separated by a clean page break, or **Hide Solution Page** to print only the blank puzzle.
- Press **`Ctrl+P`** (`Cmd+P` on macOS) to print or save as PDF.

---

## 4. Importing & Exporting Puzzles (Text, JSON & Photo OCR)

### Text & JSON Import (`Import` Button)

Click **Import** in the workspace toolbar to open the **Import Classic or Killer Puzzle** modal (maximum payload size: **64 KiB**). The importer auto-detects the format:

| Format | What Is Accepted |
| --- | --- |
| **81-Character String / SDM** | Compact 81-character row-major strings using `1`–`9` for clues and `0` or `.` for empty cells (matching `.sdm` single-line puzzles), as well as whitespace-separated 9×9 grids and ASCII box-art grids using `\|`, `+`, `-`, and `_`. |
| **SDK Multi-Line Grid** | 9 lines of 9 characters (`1`–`9`, `0`, or `.`). If your `.sdk` file includes `#`-prefixed metadata comment lines (such as `#A Author`), remove the `#` header lines before pasting. |
| **Canonical Killer JSON (v1)** | Native JSON object with `variant`, `grid`, `cages` (`cells`, `target_sum`), optional `modifiers`, and `require_full_cage_coverage`. See [docs/killer-format.md](killer-format.md) for the complete schema. |
| **F-Puzzles / SudokuPad / Hodoku JSON** | Community JSON using `cages` or `killercages`, sum keys `target_sum`/`sum`/`value` (integer or numeric string), coordinates as `"R1C1"`–`"R9C9"`, `[row, col]`, or `{"row": r, "col": c}`, and F-Puzzles 9×9 cell object arrays (`{"value": 5, "given": true}`). |

### Exporting Puzzles

- **Export String**: Copies the current board as a compact 81-character string (`0` for empty cells) to your clipboard.
- **Export JSON**: Copies the normalized workspace JSON payload (including `variant`, `grid`, `cages`, and active `modifiers`) to your clipboard.

### Photo / Screenshot OCR Importer (`/import/ocr/`)

You can digitize printed puzzles or screenshots directly from the **Import from Photo / Screenshot (OCR)** card in the Solver Workspace (backed by `POST /import/ocr/`):

1. **Choose an image**: Select a **PNG**, **JPEG**, or **WebP** file up to **5 MiB**.
2. **Extract Grid**: Click **Extract Grid**. For privacy, EXIF metadata is stripped and temporary uploaded image files are deleted after processing.
3. **Background Scanning**: The image is processed asynchronously on the background OCR worker (`Scanning image in background…`), polling `/import/ocr/<job_token>/status/` automatically.
4. **Amber Low-Confidence Review Workflow**:
   - Once extraction finishes, recognized digits are loaded onto the board as editable entries.
   - Any cell recognized with low confidence is highlighted in **amber** (with an amber outline) and labeled `"low confidence"` for screen readers, while the status card tells you how many cells need review.
   - **Verify and clear**: Click or navigate to each amber-highlighted cell and either confirm/correct it by entering a digit (`1`–`9`) or clear it (`Backspace` / `Delete` / `0`). Editing or clearing a flagged cell immediately clears its amber low-confidence highlight so you can track what remains to verify before clicking **Solve Puzzle**.

---

## 5. Daily Challenges & Optional Accounts (`/daily/`, `/account/register/`)

### Daily Sudoku Challenges (`/daily/`)

Visit **`/daily/`** (or click **Daily** in the top navigation bar) for fresh **Classic** and **Killer** puzzles published every UTC day:

- Play today's puzzles directly at `/daily/<YYYY-MM-DD>/classic/` and `/daily/<YYYY-MM-DD>/killer/`, or catch up on earlier puzzles in the **Challenge Archive**.
- When you complete a daily puzzle in Play Mode, the workspace automatically submits and verifies your solution (`POST /daily/submit/`) and updates your **Current Streak** and **Longest Streak**.

### Anonymous-First Play & Optional Accounts

The platform is **anonymous-first**: there is **no login wall** for solving, playing, using hints, importing via OCR, sharing links, printing, or playing Daily Challenges.

If you want cross-device bookmarks and personal solve history, you can create an optional free account:

| Page | URL | Purpose |
| --- | --- | --- |
| **Create Account** | `/account/register/` | Register an optional account. |
| **Sign In / Sign Out** | `/account/login/`, `/account/logout/` | Access or end your authenticated session. |
| **Password Reset** | `/account/password-reset/` | Request a password reset. |
| **Account Dashboard** | `/account/` | View **Personal Statistics & Daily Streaks** (current/longest streak, completed solves, average and best solve times by variant and difficulty), manage your **Saved Puzzle Library** (bookmark/remove saved puzzles), and browse your **Created Puzzles**. |

---

## 6. Keyboard Shortcuts & Screen-Reader Accessibility Reference (WCAG 2.2 AA)

The workspace is designed for full **WCAG 2.2 AA** compliance and complete keyboard-only operation without relying on mouse drag gestures.

> **Note**: Board keyboard shortcuts are automatically paused whenever keyboard focus is inside a text input, textarea, dropdown (`<select>`), or editable field so normal typing is never intercepted.

### Complete Keyboard Shortcuts Table

| Category | Key / Combination | Action |
| --- | --- | --- |
| **Grid Navigation** | `ArrowUp` / `ArrowDown` / `ArrowLeft` / `ArrowRight` | Move focus one cell up, down, left, or right (roving `tabindex`). |
| **Grid Navigation (WASD)** | `W` / `S` / `A` / `D` | Move focus up, down, left, or right. |
| **Multi-Cell Selection** | `Shift+Arrow` or `Shift+W`/`A`/`S`/`D` | Extend the current multi-cell selection in that direction and announce selection count. |
| **Multi-Cell Selection** | `Space` *(when grid/workspace has focus)* | Anchor the active cell into the selection, or remove it if multiple cells are selected. |
| **Clear Selection / Close Modal** | `Escape` | Close an open Import or Victory modal; otherwise collapse multi-cell selection back to the active cell. |
| **Digit / Pencil Entry** | `1` – `9` | Enter digit `1`–`9` into selected editable cells, or toggle that candidate when in Corner/Center pencil mode. |
| **Clear Cell** | `Backspace`, `Delete`, or `0` | Clear digit and pencil marks on all selected non-given cells (and clear any OCR low-confidence flag on those cells). |
| **Pencil Mode Toggle** | `P` | Cycle entry mode: `Pencil Notes` (digits) → `Pencil: Corner` → `Pencil: Center` → `Pencil Notes`. |
| **Undo** | `Ctrl+Z` (Windows/Linux) / `Cmd+Z` (macOS) | Undo the last board or cage edit. |
| **Redo** | `Ctrl+Shift+Z` / `Cmd+Shift+Z` or `Ctrl+Y` / `Cmd+Y` | Redo the last undone edit. |
| **Killer Cage Creation** | `C` *(in Killer mode with ≥1 cell selected)* | Focus and select the **Cage Sum (1–45)** input to create a cage from the current selection. |
| **Confirm Killer Cage** | `Enter` *(inside Cage Sum input)* | Create the Killer cage with the entered sum and return focus to the active grid cell. |
| **Cancel Killer Cage** | `Escape` *(inside Cage Sum input)* | Cancel cage creation, clear the sum input and multi-cell selection, and return focus to the active grid cell. |

### Keyboard-Only Killer Cage Creation

You can draw any Killer Sudoku cage without a mouse:

1. Switch the variant to **Killer** and focus the starting cell on the board.
2. Hold **`Shift`** and press **Arrow keys** (or press **`Space`** to anchor/toggle individual cells) to highlight all contiguous cells in the cage.
3. Press **`C`** to jump directly to the **Cage Sum (1–45)** input.
4. Type the target sum (for example, `15`) and press **`Enter`**. Focus automatically returns to the board so you can continue building the next cage.
5. Press **`Escape`** at any time to cancel cage creation and clear the selection.

### Screen-Reader & ARIA Architecture

- **Semantic Grid Structure**:
  - The board uses `role="grid"` with `aria-label="9 by 9 Sudoku board"`, `aria-rowcount="9"`, and `aria-colcount="9"`.
  - Each row is wrapped in `role="row"` (`aria-rowindex="1"`–`"9"`), and each of the 81 cells is a native `<button role="gridcell">` with `aria-rowindex`, `aria-colindex`, `aria-selected`, and roving `tabindex` (`0` on the active cell, `-1` on all others) so `Tab` moves cleanly into and out of the grid in a single stop.
  - Cells with rule conflicts or Play Mode mistakes carry `aria-invalid="true"`.
- **Descriptive Cell Announcements**:
  - Each cell's `aria-label` dynamically announces its coordinates, content/origin, pencil marks, validation flags, and Killer cage membership—for example:
    - `"Row 1 Column 1, given 5"`
    - `"Row 2 Column 3, empty, corner pencil marks 1 4 7, Cage sum 15 with 3 cells"`
    - `"Row 4 Column 6, value 8, conflict"`
    - `"Row 7 Column 2, value 3, low confidence"`
- **Polite Live Regions & Alerts**:
  - Dedicated `aria-live="polite"` regions (`#workspace-live-region`, `[data-killer-status]`, `#solve-result-panel`, `#hint-result-panel`, `#ocr-result-panel`, `[data-walkthrough-explanation]`, `[data-combo-results]`, and `#toast-region`) announce conflicts, Killer cage selection/creation status, background solve/OCR completion, hint text, and walkthrough steps without stealing focus.
  - Validation, import, and solver errors use `role="alert"` so critical issues are surfaced immediately.

### Visual Accessibility, Dark Mode & Reduced Motion

- **High-Contrast Focus Indicators & Tokens**: All interactive cells and controls render clear `:focus-visible` outlines (3px indigo ring in light mode; light-indigo ring in dark mode). Mistake, conflict, and Killer cage tint tokens are tuned for WCAG 2.2 AA contrast (`≥ 4.5:1`), and Killer cages use a colorblind-safe Okabe-Ito pastel palette paired with dashed borders so color is never the sole indicator.
- **Dark Mode & System Theme**: Click **Toggle Theme** in the top navigation bar (tracked via `aria-pressed`) to switch between Light and Dark themes. On first visit, the app automatically follows your OS `prefers-color-scheme: dark` setting without overwriting it until you explicitly toggle, after which your choice is saved in `localStorage` (`sudoku-solver-theme`).
- **Reduced Motion**: When your operating system enables **Reduce Motion** (`@media (prefers-reduced-motion: reduce)`), the stylesheet automatically disables CSS transitions, loading spinner animations, and the Play Mode victory modal entrance animation.
