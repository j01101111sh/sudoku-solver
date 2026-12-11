/**
 * CSP-safe DOM controllers for the interactive Sudoku & Killer Sudoku workspace
 * and the Killer Cage Combination Calculator.
 *
 * Strictly uses CSS classes and `DOMParser`-sanitized partial swaps — zero
 * inline `style` mutations, zero `innerHTML`, and zero executable `<script>` tags.
 */

import { fetchPartial, PartialRequestError, showToast, swapPartial } from "../partials";
import { BoardStore } from "./boardStore";
import { combinationKey, getKillerCombinations } from "./combinations";
import {
  assignCageColorIndices,
  computeCageBorders,
  coordToIndex,
  getCageTopLeftIndex,
  indexToCoord,
} from "./killerCages";
import {
  BOARD_SIZE,
  BOX_SIZE,
  CELL_COUNT,
  type PresetPuzzle,
  type PuzzleVariant,
  type SolveStepPayload,
} from "./types";
import { reconstructWalkthroughStep, type WalkthroughSnapshot } from "./walkthroughState";

/** Backoff schedule (ms) used when polling pending async solve jobs. */
const POLL_BACKOFF_MS: readonly number[] = [500, 1000, 2000];

/** Maximum number of poll requests before stopping gracefully. */
const MAX_POLL_ATTEMPTS = 40;

/** Number of colorblind-safe Killer cage tint slots defined in `main.css`. */
const CAGE_PALETTE_SIZE = 4;

/** Expected JSON payload embedded in `#solve-payload-data` inside `#solve_result`. */
interface SolvePayloadJson {
  readonly solution_status?: string;
  readonly solution?: string | null;
  readonly second_solution?: string | null;
  readonly error_message?: string;
}

/**
 * Safely reads and parses a `<script type="application/json">` element by ID.
 *
 * @param root - Document or element scope to search.
 * @param id - Element ID of the JSON script tag.
 * @returns Parsed JSON value, or `null` when absent or invalid.
 */
function readJsonScript<T>(root: Document | Element, id: string): T | null {
  const scriptEl =
    "getElementById" in root ? root.getElementById(id) : root.querySelector(`#${id}`);
  if (scriptEl === null || scriptEl.textContent === null) {
    return null;
  }
  try {
    return JSON.parse(scriptEl.textContent) as T;
  } catch {
    return null;
  }
}

/**
 * Checks whether an event target is an interactive text/form control where
 * global board keyboard shortcuts should not intercept typing.
 *
 * @param target - Event target to inspect.
 * @returns `true` if `target` is an input, textarea, select, or contenteditable node.
 */
function isEditableFormTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) {
    return false;
  }
  const tag = target.tagName.toUpperCase();
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.hasAttribute("contenteditable")
  );
}

/**
 * Parses a comma-separated string of Sudoku digits (`1..9`).
 *
 * @param raw - Raw CSV string (for example, `"1, 4, 8"`).
 * @returns Deduplicated sorted array of valid digits, or `null` if invalid tokens exist.
 */
function parseDigitCsv(raw: string): number[] | null {
  const tokens = raw
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

  const digits = new Set<number>();
  for (const token of tokens) {
    if (!/^\d+$/.test(token)) {
      return null;
    }
    const digit = Number(token);
    if (!Number.isInteger(digit) || digit < 1 || digit > BOARD_SIZE) {
      return null;
    }
    digits.add(digit);
  }
  return Array.from(digits).sort((a, b) => a - b);
}

/**
 * Renders a list of matching Killer combinations (or an error/empty message)
 * into a `[data-combo-results]` container with clickable scratchpad strike-through.
 *
 * @param container - Target `[data-combo-results]` container.
 * @param size - Cage size (`1..9`).
 * @param targetSum - Target sum (`1..45`).
 * @param include - Required digits (`1..9`).
 * @param exclude - Excluded digits (`1..9`).
 * @param struckKeys - Persistent set of struck-through combination keys.
 * @param errorMessage - Optional validation error message to display instead of results.
 */
function renderCombinationResults(
  container: Element,
  size: number,
  targetSum: number,
  include: readonly number[],
  exclude: readonly number[],
  struckKeys: Set<string>,
  errorMessage?: string,
): void {
  const doc = container.ownerDocument;
  const card = doc.createElement("div");
  card.setAttribute("data-combination-list", "");
  card.classList.add(
    "rounded-2xl",
    "border",
    "border-slate-200",
    "bg-white",
    "p-4",
    "shadow-xs",
    "dark:border-slate-800",
    "dark:bg-slate-900",
  );

  if (errorMessage !== undefined) {
    card.setAttribute("data-combo-count", "0");
    const alert = doc.createElement("div");
    alert.setAttribute("role", "alert");
    alert.setAttribute("data-combo-error", "");
    alert.classList.add(
      "rounded-xl",
      "border",
      "border-rose-200",
      "bg-rose-50",
      "p-3",
      "text-sm",
      "text-rose-900",
      "dark:border-rose-800/80",
      "dark:bg-rose-950/60",
      "dark:text-rose-100",
    );
    alert.textContent = errorMessage;
    card.append(alert);
    container.replaceChildren(card);
    return;
  }

  let combinations: readonly (readonly number[])[];
  try {
    combinations = getKillerCombinations(size, targetSum, { include, exclude });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : "Invalid combination parameters.";
    renderCombinationResults(container, size, targetSum, include, exclude, struckKeys, message);
    return;
  }

  card.setAttribute("data-combo-count", String(combinations.length));

  const header = doc.createElement("div");
  header.classList.add(
    "flex",
    "flex-wrap",
    "items-center",
    "justify-between",
    "gap-2",
    "border-b",
    "border-slate-100",
    "pb-2.5",
    "dark:border-slate-800",
  );

  const title = doc.createElement("p");
  title.classList.add("text-sm", "font-semibold", "text-slate-900", "dark:text-white");
  title.textContent = `Size ${String(size)} · Sum ${String(targetSum)}`;

  const count = doc.createElement("span");
  count.classList.add("font-mono", "text-xs", "text-slate-500", "dark:text-slate-400");
  count.textContent = `${String(combinations.length)} combination${combinations.length === 1 ? "" : "s"}`;

  header.append(title, count);
  card.append(header);

  if (combinations.length === 0) {
    const empty = doc.createElement("p");
    empty.setAttribute("data-combo-empty", "");
    empty.classList.add("mt-3", "text-sm", "text-slate-600", "dark:text-slate-300");
    empty.textContent = "No valid distinct-digit combinations match these constraints.";
    card.append(empty);
  } else {
    const list = doc.createElement("ul");
    list.classList.add("mt-3", "flex", "flex-wrap", "gap-2");
    list.setAttribute("aria-label", "Matching Killer cage digit combinations");

    for (const combo of combinations) {
      const key = combinationKey(combo);
      const isStruck = struckKeys.has(key);

      const item = doc.createElement("li");
      const button = doc.createElement("button");
      button.type = "button";
      button.setAttribute("data-combo-item", "");
      button.setAttribute("data-combo-key", key);
      button.setAttribute("aria-pressed", isStruck ? "true" : "false");
      button.classList.add(
        "inline-flex",
        "items-center",
        "rounded-lg",
        "border",
        "border-indigo-200",
        "bg-indigo-50",
        "px-3",
        "py-1.5",
        "font-mono",
        "text-sm",
        "font-semibold",
        "text-indigo-900",
        "transition-opacity",
        "hover:bg-indigo-100",
        "dark:border-indigo-800",
        "dark:bg-indigo-950/60",
        "dark:text-indigo-200",
        "dark:hover:bg-indigo-900/60",
      );
      if (isStruck) {
        button.classList.add("combo-struck");
      }
      button.textContent = combo.join(" + ");

      item.append(button);
      list.append(item);
    }

    card.append(list);
  }

  container.replaceChildren(card);
}

/**
 * Wires interactive client-side filtering and scratchpad strike-through on a
 * single combination calculator root (`[data-combination-calculator]` or
 * `[data-combination-drawer]`), optionally synchronized with a {@link BoardStore}.
 *
 * @param container - Calculator root element.
 * @param store - Optional {@link BoardStore} for `[data-combo-sync-cage]` auto-sync.
 * @returns Cleanup function removing all attached listeners.
 */
function bindCombinationContainer(container: HTMLElement, store?: BoardStore): () => void {
  if (container.dataset.comboBound === "true") {
    return () => {
      // Already bound by another initializer.
    };
  }
  container.dataset.comboBound = "true";

  const sizeInput = container.querySelector<HTMLInputElement>("[data-combo-size]");
  const sumInput = container.querySelector<HTMLInputElement>("[data-combo-sum]");
  const includeCsvInput = container.querySelector<HTMLInputElement>("[data-combo-include-input]");
  const excludeCsvInput = container.querySelector<HTMLInputElement>("[data-combo-exclude-input]");
  const syncCheckbox = container.querySelector<HTMLInputElement>("[data-combo-sync-cage]");
  const form = container.querySelector<HTMLFormElement>("[data-combination-form]");
  const resultsEl = container.querySelector<HTMLElement>("[data-combo-results]");

  const includeButtons = Array.from(
    container.querySelectorAll<HTMLButtonElement>("[data-combo-include-digit]"),
  );
  const excludeButtons = Array.from(
    container.querySelectorAll<HTMLButtonElement>("[data-combo-exclude-digit]"),
  );

  const includeSet = new Set<number>();
  const excludeSet = new Set<number>();
  const struckKeys = new Set<string>();

  const syncChipButtonStates = (): void => {
    for (const btn of includeButtons) {
      const digit = Number(btn.getAttribute("data-combo-include-digit"));
      const active = includeSet.has(digit);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.classList.toggle("bg-emerald-600", active);
      btn.classList.toggle("text-white", active);
      btn.classList.toggle("border-emerald-600", active);
    }
    for (const btn of excludeButtons) {
      const digit = Number(btn.getAttribute("data-combo-exclude-digit"));
      const active = excludeSet.has(digit);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.classList.toggle("bg-rose-600", active);
      btn.classList.toggle("text-white", active);
      btn.classList.toggle("border-rose-600", active);
    }
  };

  const recompute = (): void => {
    if (resultsEl === null) {
      return;
    }

    const rawSize = sizeInput?.value.trim() ?? "";
    const rawSum = sumInput?.value.trim() ?? "";
    const size = Number(rawSize);
    const targetSum = Number(rawSum);

    if (rawSize.length === 0 || !Number.isInteger(size) || size < 1 || size > BOARD_SIZE) {
      renderCombinationResults(
        resultsEl,
        size,
        targetSum,
        [],
        [],
        struckKeys,
        "Cage size must be an integer between 1 and 9.",
      );
      return;
    }

    if (rawSum.length === 0 || !Number.isInteger(targetSum) || targetSum < 1 || targetSum > 45) {
      renderCombinationResults(
        resultsEl,
        size,
        targetSum,
        [],
        [],
        struckKeys,
        "Target sum must be an integer between 1 and 45.",
      );
      return;
    }

    let includeDigits: number[] = Array.from(includeSet).sort((a, b) => a - b);
    let excludeDigits: number[] = Array.from(excludeSet).sort((a, b) => a - b);

    if (includeCsvInput !== null) {
      const parsed = parseDigitCsv(includeCsvInput.value);
      if (parsed === null) {
        renderCombinationResults(
          resultsEl,
          size,
          targetSum,
          [],
          [],
          struckKeys,
          "Include digits must be comma-separated integers between 1 and 9.",
        );
        return;
      }
      includeDigits = parsed;
    }

    if (excludeCsvInput !== null) {
      const parsed = parseDigitCsv(excludeCsvInput.value);
      if (parsed === null) {
        renderCombinationResults(
          resultsEl,
          size,
          targetSum,
          [],
          [],
          struckKeys,
          "Exclude digits must be comma-separated integers between 1 and 9.",
        );
        return;
      }
      excludeDigits = parsed;
    }

    renderCombinationResults(resultsEl, size, targetSum, includeDigits, excludeDigits, struckKeys);
  };

  const syncFromSelectedCage = (): void => {
    if (store === undefined || syncCheckbox === null || !syncCheckbox.checked) {
      return;
    }
    const cage = store.getCageAt(store.activeCell);
    if (cage === null) {
      return;
    }

    if (sizeInput !== null) {
      sizeInput.value = String(cage.cells.length);
    }
    if (sumInput !== null) {
      sumInput.value = String(cage.targetSum);
    }

    includeSet.clear();
    for (const cell of cage.cells) {
      const digit = store.values[coordToIndex(cell.row, cell.col)] ?? 0;
      if (digit >= 1 && digit <= BOARD_SIZE) {
        includeSet.add(digit);
        excludeSet.delete(digit);
      }
    }
    syncChipButtonStates();
    recompute();
  };

  const handleInputChange = (): void => {
    recompute();
  };

  const handleFormSubmit = (event: Event): void => {
    event.preventDefault();
    recompute();
  };

  const handleContainerClick = (event: Event): void => {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }

    const incBtn = target.closest<HTMLButtonElement>("[data-combo-include-digit]");
    if (incBtn !== null) {
      const digit = Number(incBtn.getAttribute("data-combo-include-digit"));
      if (Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE) {
        if (includeSet.has(digit)) {
          includeSet.delete(digit);
        } else {
          includeSet.add(digit);
          excludeSet.delete(digit);
        }
        syncChipButtonStates();
        recompute();
      }
      return;
    }

    const excBtn = target.closest<HTMLButtonElement>("[data-combo-exclude-digit]");
    if (excBtn !== null) {
      const digit = Number(excBtn.getAttribute("data-combo-exclude-digit"));
      if (Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE) {
        if (excludeSet.has(digit)) {
          excludeSet.delete(digit);
        } else {
          excludeSet.add(digit);
          includeSet.delete(digit);
        }
        syncChipButtonStates();
        recompute();
      }
      return;
    }

    const comboItem = target.closest<HTMLElement>("[data-combo-item]");
    if (comboItem !== null) {
      const key =
        comboItem.getAttribute("data-combo-key") ??
        (comboItem.textContent ?? "")
          .split("+")
          .map((s) => Number(s.trim()))
          .filter((n) => Number.isInteger(n) && n >= 1 && n <= BOARD_SIZE)
          .sort((a, b) => a - b)
          .join(",");
      if (key.length > 0) {
        if (struckKeys.has(key)) {
          struckKeys.delete(key);
          comboItem.classList.remove("combo-struck");
          comboItem.setAttribute("aria-pressed", "false");
        } else {
          struckKeys.add(key);
          comboItem.classList.add("combo-struck");
          comboItem.setAttribute("aria-pressed", "true");
        }
      }
    }
  };

  const handleSyncChange = (): void => {
    if (syncCheckbox?.checked === true) {
      syncFromSelectedCage();
    }
  };

  sizeInput?.addEventListener("input", handleInputChange);
  sumInput?.addEventListener("input", handleInputChange);
  includeCsvInput?.addEventListener("input", handleInputChange);
  excludeCsvInput?.addEventListener("input", handleInputChange);
  form?.addEventListener("submit", handleFormSubmit);
  container.addEventListener("click", handleContainerClick);
  syncCheckbox?.addEventListener("change", handleSyncChange);

  const unsubscribeStore = store !== undefined ? store.subscribe(syncFromSelectedCage) : null;

  // Initial client-side hydration so pre-rendered chips get interactive strike-through buttons.
  recompute();

  return (): void => {
    sizeInput?.removeEventListener("input", handleInputChange);
    sumInput?.removeEventListener("input", handleInputChange);
    includeCsvInput?.removeEventListener("input", handleInputChange);
    excludeCsvInput?.removeEventListener("input", handleInputChange);
    form?.removeEventListener("submit", handleFormSubmit);
    container.removeEventListener("click", handleContainerClick);
    syncCheckbox?.removeEventListener("change", handleSyncChange);
    unsubscribeStore?.();
    delete container.dataset.comboBound;
  };
}

/**
 * Initializes all standalone `[data-combination-calculator]` and uninitialized
 * `[data-combination-drawer]` widgets in `root`.
 *
 * @param root - Target document to search. Defaults to `document`.
 * @returns Cleanup callback that removes all bound listeners.
 */
export function initCombinationCalculator(root: Document = document): () => void {
  const containers = Array.from(
    root.querySelectorAll<HTMLElement>("[data-combination-calculator], [data-combination-drawer]"),
  );

  const cleanups = containers.map((container) => bindCombinationContainer(container));

  return (): void => {
    for (const cleanup of cleanups) {
      cleanup();
    }
  };
}

/**
 * Ensures `[data-sudoku-grid]` contains 81 interactive `<button role="gridcell">`
 * elements with required `data-cell-*` and box-border classes, hydrating server-rendered
 * cells when present or creating them if empty.
 *
 * @param gridEl - Grid container element.
 * @returns Ordered 81-element array of cell button elements.
 */
function hydrateGridCells(gridEl: HTMLElement): HTMLButtonElement[] {
  const existing = Array.from(
    gridEl.querySelectorAll<HTMLButtonElement>("[data-cell-index]"),
  );

  let cells: HTMLButtonElement[];
  if (existing.length === CELL_COUNT) {
    cells = existing.sort(
      (a, b) => Number(a.getAttribute("data-cell-index")) - Number(b.getAttribute("data-cell-index")),
    );
  } else {
    const doc = gridEl.ownerDocument;
    cells = [];
    const fragment = doc.createDocumentFragment();
    for (let row = 0; row < BOARD_SIZE; row += 1) {
      const rowWrapper = doc.createElement("div");
      rowWrapper.setAttribute("role", "row");
      rowWrapper.classList.add("contents");
      for (let col = 0; col < BOARD_SIZE; col += 1) {
        const idx = coordToIndex(row, col);
        const btn = doc.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", "gridcell");
        btn.setAttribute("data-cell-index", String(idx));
        btn.setAttribute("data-cell-row", String(row));
        btn.setAttribute("data-cell-col", String(col));
        btn.setAttribute("aria-label", `Row ${String(row + 1)}, Column ${String(col + 1)}`);
        rowWrapper.append(btn);
        cells.push(btn);
      }
      fragment.append(rowWrapper);
    }
    gridEl.replaceChildren(fragment);
  }

  for (let idx = 0; idx < cells.length; idx += 1) {
    const cell = cells[idx];
    if (cell === undefined) {
      continue;
    }
    const { row, col } = indexToCoord(idx);
    cell.classList.add("sudoku-cell");
    if (col === 2 || col === 5) {
      cell.classList.add("box-border-right");
    }
    if (row === 2 || row === 5) {
      cell.classList.add("box-border-bottom");
    }
  }

  return cells;
}

/**
 * Initializes the interactive Classic & Killer Sudoku workspace controller
 * inside `[data-sudoku-workspace]`.
 *
 * Wires the 9x9 grid, keyboard and pointer/touch drag selection, touch keypad,
 * Killer cage editor, sync + async polling solver, 3-level progressive hints,
 * deterministic walkthrough scrubber, and synced combination calculator drawer.
 *
 * @param root - Target document containing `[data-sudoku-workspace]`. Defaults to `document`.
 * @returns Cleanup function detaching all listeners, timers, and subscriptions.
 */
export function initSudokuWorkspace(root: Document = document): () => void {
  const workspace = root.querySelector<HTMLElement>("[data-sudoku-workspace]");
  if (workspace === null) {
    return () => {
      // No Sudoku workspace mounted on this page.
    };
  }

  const gridEl = workspace.querySelector<HTMLElement>("[data-sudoku-grid]");
  if (gridEl === null) {
    return () => {
      // No grid container found inside workspace.
    };
  }

  const store = new BoardStore();
  const cells = hydrateGridCells(gridEl);

  const solveUrl = workspace.getAttribute("data-solve-url") ?? "/solve/";
  const hintUrl = workspace.getAttribute("data-hint-url") ?? "/hints/";

  const presets = readJsonScript<PresetPuzzle[]>(root, "puzzle-presets-data") ?? [];
  const variantButtons = Array.from(
    workspace.querySelectorAll<HTMLButtonElement>("[data-variant-btn]"),
  );
  const presetSelect = workspace.querySelector<HTMLSelectElement>("[data-preset-select]");
  const killerControls = workspace.querySelector<HTMLElement>("[data-killer-controls]");
  const killerCellsCount = workspace.querySelector<HTMLElement>("[data-killer-cells-count]");
  const killerSumTotal = workspace.querySelector<HTMLElement>("[data-killer-sum-total]");
  const cageSumInput = workspace.querySelector<HTMLInputElement>("[data-cage-sum-input]");
  const createCageBtn = workspace.querySelector<HTMLButtonElement>("[data-create-cage-btn]");
  const deleteCageBtn = workspace.querySelector<HTMLButtonElement>("[data-delete-cage-btn]");
  const autofillCagesBtn = workspace.querySelector<HTMLButtonElement>("[data-autofill-cages-btn]");
  const clearCagesBtn = workspace.querySelector<HTMLButtonElement>("[data-clear-cages-btn]");
  const digitKeyButtons = Array.from(
    workspace.querySelectorAll<HTMLButtonElement>("[data-digit-key]"),
  );
  const clearKeyBtn = workspace.querySelector<HTMLButtonElement>("[data-clear-key]");
  const pencilToggleBtn = workspace.querySelector<HTMLButtonElement>("[data-pencil-toggle]");
  const undoBtn = workspace.querySelector<HTMLButtonElement>("[data-undo-btn]");
  const redoBtn = workspace.querySelector<HTMLButtonElement>("[data-redo-btn]");
  const solveBtn = workspace.querySelector<HTMLButtonElement>("[data-solve-btn]");
  const hintBtn = workspace.querySelector<HTMLButtonElement>("[data-hint-btn]");
  const walkthroughBtn = workspace.querySelector<HTMLButtonElement>("[data-walkthrough-btn]");
  const clearBoardBtn = workspace.querySelector<HTMLButtonElement>("[data-clear-board-btn]");
  const solveResultPanel = root.getElementById("solve-result-panel");
  const hintResultPanel = root.getElementById("hint-result-panel");
  const combinationDrawer = workspace.querySelector<HTMLElement>("[data-combination-drawer]");

  const cleanupDrawer =
    combinationDrawer !== null ? bindCombinationContainer(combinationDrawer, store) : null;

  // Ephemeral visual state for hints, walkthrough scrubbing, and async job polling.
  let activeHintStep: SolveStepPayload | null = null;
  let walkthroughInitialGrid: string | null = null;
  let walkthroughSteps: readonly SolveStepPayload[] = [];
  let walkthroughIndex = -1;
  let walkthroughSnapshot: WalkthroughSnapshot | null = null;

  let isPointerDragging = false;
  let isDisposed = false;
  let pollTimerId: ReturnType<typeof setTimeout> | null = null;
  let pollAbortController: AbortController | null = null;

  const cancelActivePoll = (): void => {
    if (pollTimerId !== null) {
      clearTimeout(pollTimerId);
      pollTimerId = null;
    }
    if (pollAbortController !== null) {
      pollAbortController.abort();
      pollAbortController = null;
    }
  };

  const clearStepOverlays = (): void => {
    activeHintStep = null;
    walkthroughInitialGrid = null;
    walkthroughSteps = [];
    walkthroughIndex = -1;
    walkthroughSnapshot = null;
  };

  /** Renders all 81 board cells, toolbar states, and Killer cage summaries. */
  const render = (): void => {
    const activeCoord = indexToCoord(store.activeCell);
    const activeBox =
      Math.floor(activeCoord.row / BOX_SIZE) * BOX_SIZE + Math.floor(activeCoord.col / BOX_SIZE);

    const displayValues =
      walkthroughSnapshot !== null ? walkthroughSnapshot.values : store.values;
    const activeDigit = displayValues[store.activeCell] ?? 0;
    const conflicts = walkthroughSnapshot !== null ? new Set<number>() : store.getConflictCells();
    const selected = store.selectedCells;

    // Killer cage geometry (borders, 4-color tints, top-left badges)
    const isKiller = store.variant === "killer";
    const cageBorders = isKiller ? computeCageBorders(store.cages) : null;
    const cageColors = isKiller ? assignCageColorIndices(store.cages, CAGE_PALETTE_SIZE) : null;
    const cellToCageId = new Map<number, number>();
    const topLeftSumByCell = new Map<number, number>();

    if (isKiller) {
      for (const cage of store.cages) {
        if (cage.cells.length > 0) {
          topLeftSumByCell.set(getCageTopLeftIndex(cage), cage.targetSum);
        }
        for (const cell of cage.cells) {
          cellToCageId.set(coordToIndex(cell.row, cell.col), cage.id);
        }
      }
    }

    // Active step highlights (from either walkthrough scrubber or single hint)
    const causeCells = new Set<number>();
    const targetCells = new Set<number>();
    const eliminatedCells = new Set<number>();

    if (walkthroughSnapshot !== null) {
      for (const idx of walkthroughSnapshot.highlightCells) {
        causeCells.add(idx);
      }
      for (const idx of walkthroughSnapshot.targetCells) {
        targetCells.add(idx);
      }
      for (const idx of walkthroughSnapshot.eliminatedByCell.keys()) {
        eliminatedCells.add(idx);
      }
    } else if (activeHintStep !== null) {
      for (const [r, c] of activeHintStep.highlight_cells) {
        causeCells.add(coordToIndex(r, c));
      }
      for (const p of activeHintStep.placements) {
        targetCells.add(coordToIndex(p.row, p.col));
      }
      for (const e of activeHintStep.eliminations) {
        const idx = coordToIndex(e.row, e.col);
        targetCells.add(idx);
        eliminatedCells.add(idx);
      }
    }

    for (let idx = 0; idx < CELL_COUNT; idx += 1) {
      const cellEl = cells[idx];
      if (cellEl === undefined) {
        continue;
      }

      const { row, col } = indexToCoord(idx);
      const cellBox = Math.floor(row / BOX_SIZE) * BOX_SIZE + Math.floor(col / BOX_SIZE);
      const value = displayValues[idx] ?? 0;
      const origin = store.origins[idx] ?? "empty";
      const isSelected = selected.has(idx);
      const isActive = idx === store.activeCell;
      const isPeer =
        !isSelected &&
        (row === activeCoord.row || col === activeCoord.col || cellBox === activeBox);
      const isSameDigit = activeDigit !== 0 && value === activeDigit && !isActive;

      cellEl.classList.toggle("cell-selected", isSelected);
      cellEl.classList.toggle("cell-active", isActive);
      cellEl.classList.toggle("cell-peer", isPeer);
      cellEl.classList.toggle("cell-same-digit", isSameDigit);
      cellEl.classList.toggle("cell-conflict", conflicts.has(idx));
      cellEl.classList.toggle("cell-given", origin === "given");
      cellEl.classList.toggle("cell-user", origin === "user");
      cellEl.classList.toggle(
        "cell-solved",
        origin === "solved" || (walkthroughSnapshot !== null && value !== 0 && origin === "empty"),
      );
      cellEl.classList.toggle("cell-step-cause", causeCells.has(idx));
      cellEl.classList.toggle("cell-step-target", targetCells.has(idx));
      cellEl.classList.toggle("cell-step-eliminated", eliminatedCells.has(idx));

      // Clear previous cage tint classes and apply current deterministic tint
      for (let t = 0; t <= CAGE_PALETTE_SIZE; t += 1) {
        cellEl.classList.remove(`cage-tint-${String(t)}`);
      }
      const cageId = cellToCageId.get(idx);
      if (cageId !== undefined && cageColors !== null) {
        const tint = cageColors.get(cageId);
        if (tint !== undefined) {
          cellEl.classList.add(`cage-tint-${String(tint)}`);
        }
      }

      cellEl.setAttribute("aria-selected", isSelected ? "true" : "false");
      cellEl.tabIndex = isActive ? 0 : -1;

      const children: Node[] = [];

      // Killer cage dashed inner border overlay
      if (cageBorders !== null) {
        const flags = cageBorders.get(idx);
        if (flags !== undefined) {
          const overlay = root.createElement("span");
          overlay.classList.add("cage-overlay");
          overlay.setAttribute("aria-hidden", "true");
          if (flags.top) {
            overlay.classList.add("cage-border-top");
          }
          if (flags.right) {
            overlay.classList.add("cage-border-right");
          }
          if (flags.bottom) {
            overlay.classList.add("cage-border-bottom");
          }
          if (flags.left) {
            overlay.classList.add("cage-border-left");
          }
          children.push(overlay);
        }
      }

      // Top-left Killer cage sum badge
      const cageSum = topLeftSumByCell.get(idx);
      if (cageSum !== undefined) {
        const badge = root.createElement("span");
        badge.classList.add("cage-sum-badge");
        badge.setAttribute("data-cage-sum-badge", String(cageSum));
        badge.textContent = String(cageSum);
        children.push(badge);
      }

      if (value !== 0) {
        const valSpan = root.createElement("span");
        valSpan.classList.add("cell-value");
        valSpan.textContent = String(value);
        children.push(valSpan);
      } else {
        const corner = store.cornerNotes[idx];
        if (corner !== undefined && corner.size > 0) {
          const cornerEl = root.createElement("span");
          cornerEl.classList.add("pencil-corner");
          cornerEl.setAttribute("aria-hidden", "true");
          for (let d = 1; d <= BOARD_SIZE; d += 1) {
            const slot = root.createElement("span");
            slot.textContent = corner.has(d) ? String(d) : "";
            cornerEl.append(slot);
          }
          children.push(cornerEl);
        }

        const center = store.centerNotes[idx];
        if (center !== undefined && center.size > 0) {
          const centerEl = root.createElement("span");
          centerEl.classList.add("pencil-center");
          centerEl.setAttribute("aria-hidden", "true");
          centerEl.textContent = Array.from(center)
            .sort((a, b) => a - b)
            .join("");
          children.push(centerEl);
        }
      }

      cellEl.replaceChildren(...children);
    }

    // Sync variant buttons and Killer controls visibility
    for (const btn of variantButtons) {
      const btnVariant = btn.getAttribute("data-variant-btn");
      const active = btnVariant === store.variant;
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.classList.toggle("bg-indigo-600", active);
      btn.classList.toggle("text-white", active);
    }

    if (killerControls !== null) {
      killerControls.classList.toggle("hidden", !isKiller);
    }

    if (isKiller) {
      const integrity = store.getCageIntegrity();
      if (killerCellsCount !== null) {
        killerCellsCount.textContent = String(integrity.cellsAssigned);
      }
      if (killerSumTotal !== null) {
        killerSumTotal.textContent = String(integrity.totalSum);
      }
    }

    // Sync pencil mode toggle and undo/redo button states
    if (pencilToggleBtn !== null) {
      const isPencilOn = store.pencilMode !== "none";
      pencilToggleBtn.setAttribute("aria-pressed", isPencilOn ? "true" : "false");
      pencilToggleBtn.textContent =
        store.pencilMode === "none"
          ? "Pencil Notes"
          : store.pencilMode === "corner"
            ? "Pencil: Corner"
            : "Pencil: Center";
    }
    if (undoBtn !== null) {
      undoBtn.disabled = !store.canUndo;
    }
    if (redoBtn !== null) {
      redoBtn.disabled = !store.canRedo;
    }
  };

  /**
   * Hydrates a newly swapped `#solve-result-panel`:
   * - Applies solution JSON if `[data-solve-payload]` is present.
   * - Wires Solution 1 / Solution 2 toggle when `second_solution` is provided.
   * - Starts gentle-backoff polling when `[data-job-pending][data-poll-url]` is present.
   */
  const hydrateSolveResultPanel = (attempt = 0): void => {
    if (solveResultPanel === null || isDisposed) {
      return;
    }

    const pendingEl = solveResultPanel.querySelector<HTMLElement>("[data-job-pending]");
    if (pendingEl !== null) {
      const pollUrl = pendingEl.getAttribute("data-poll-url")?.trim() ?? "";
      if (pollUrl.length === 0 || attempt >= MAX_POLL_ATTEMPTS) {
        if (attempt >= MAX_POLL_ATTEMPTS) {
          showToast("Solving is still running in the background. Please try again shortly.", "info", root);
        }
        return;
      }

      const delay = POLL_BACKOFF_MS[Math.min(attempt, POLL_BACKOFF_MS.length - 1)] ?? 2000;
      pollTimerId = setTimeout(() => {
        pollTimerId = null;
        if (isDisposed) {
          return;
        }
        const controller = new AbortController();
        pollAbortController = controller;

        void (async (): Promise<void> => {
          try {
            const html = await fetchPartial(pollUrl, {
              method: "GET",
              signal: controller.signal,
            });
            if (isDisposed) {
              return;
            }
            swapPartial(solveResultPanel, html);
            hydrateSolveResultPanel(attempt + 1);
          } catch (error: unknown) {
            if (isDisposed || (error instanceof Error && error.name === "AbortError")) {
              return;
            }
            showToast("Failed to check background solve status.", "error", root);
          } finally {
            if (pollAbortController === controller) {
              pollAbortController = null;
            }
          }
        })();
      }, delay);
      return;
    }

    const resultArticle = solveResultPanel.querySelector<HTMLElement>("[data-solve-result]");
    if (resultArticle === null) {
      return;
    }

    const payload = readJsonScript<SolvePayloadJson>(solveResultPanel, "solve-payload-data");
    if (payload === null) {
      return;
    }

    const primarySolution = typeof payload.solution === "string" ? payload.solution : null;
    const secondarySolution =
      typeof payload.second_solution === "string" ? payload.second_solution : null;

    if (primarySolution !== null && primarySolution.length === CELL_COUNT) {
      store.applySolution(primarySolution);

      if (secondarySolution !== null && secondarySolution.length === CELL_COUNT) {
        let showingSecond = false;
        const toggleBtn = root.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.setAttribute("data-toggle-solution-btn", "");
        toggleBtn.classList.add(
          "mt-3",
          "rounded-lg",
          "border",
          "border-amber-300",
          "bg-amber-50",
          "px-3",
          "py-1.5",
          "text-xs",
          "font-semibold",
          "text-amber-900",
          "hover:bg-amber-100",
          "dark:border-amber-700",
          "dark:bg-amber-950/60",
          "dark:text-amber-100",
          "dark:hover:bg-amber-900/60",
        );
        toggleBtn.textContent = "Show Alternate Solution (2 / 2)";

        toggleBtn.addEventListener("click", () => {
          showingSecond = !showingSecond;
          store.applySolution(showingSecond ? secondarySolution : primarySolution);
          toggleBtn.textContent = showingSecond
            ? "Show Primary Solution (1 / 2)"
            : "Show Alternate Solution (2 / 2)";
        });

        resultArticle.append(toggleBtn);
      }
    }
  };

  /** Wires progressive hint application inside `#hint-result-panel`. */
  const hydrateHintPanel = (): void => {
    if (hintResultPanel === null) {
      return;
    }

    const step = readJsonScript<SolveStepPayload>(hintResultPanel, "hint-step-data");
    activeHintStep = step;
    render();

    const applyBtn = hintResultPanel.querySelector<HTMLButtonElement>("[data-apply-hint-btn]");
    if (applyBtn !== null && step !== null) {
      applyBtn.addEventListener("click", () => {
        const previousMode = store.pencilMode;
        if (previousMode !== "none") {
          store.togglePencilMode("none");
        }
        for (const placement of step.placements) {
          const idx = coordToIndex(placement.row, placement.col);
          store.selectCell(idx);
          store.enterDigit(placement.digit);
        }
        if (previousMode !== "none") {
          store.togglePencilMode(previousMode);
        }
        activeHintStep = null;
        applyBtn.disabled = true;
        applyBtn.textContent = "Hint Applied";
        render();
      });
    }
  };

  /** Wires Prev/Next walkthrough scrubbing inside `#hint-result-panel`. */
  const hydrateWalkthroughPanel = (): void => {
    if (hintResultPanel === null) {
      return;
    }

    const steps = readJsonScript<SolveStepPayload[]>(hintResultPanel, "walkthrough-steps-data");
    if (steps === null || steps.length === 0) {
      return;
    }

    walkthroughInitialGrid = store.values.join("");
    walkthroughSteps = steps;
    walkthroughIndex = -1;
    walkthroughSnapshot = null;

    const prevBtn = hintResultPanel.querySelector<HTMLButtonElement>("[data-walkthrough-prev]");
    const nextBtn = hintResultPanel.querySelector<HTMLButtonElement>("[data-walkthrough-next]");
    const counterEl = hintResultPanel.querySelector<HTMLElement>("[data-walkthrough-counter]");
    const explanationEl = hintResultPanel.querySelector<HTMLElement>(
      "[data-walkthrough-explanation]",
    );

    const updateWalkthroughView = (): void => {
      if (walkthroughInitialGrid === null) {
        return;
      }

      if (walkthroughIndex < 0) {
        walkthroughSnapshot = null;
        if (counterEl !== null) {
          counterEl.textContent = `Step 0 / ${String(walkthroughSteps.length)}`;
        }
        if (explanationEl !== null) {
          explanationEl.textContent = "Use Next Step to step through each deduction on the board.";
        }
      } else {
        walkthroughSnapshot = reconstructWalkthroughStep(
          walkthroughInitialGrid,
          walkthroughSteps,
          walkthroughIndex,
        );
        if (counterEl !== null) {
          counterEl.textContent = `Step ${String(walkthroughSnapshot.stepIndex + 1)} / ${String(walkthroughSteps.length)}`;
        }
        if (explanationEl !== null) {
          explanationEl.textContent =
            walkthroughSnapshot.activeStep?.explanation ?? "Step complete.";
        }
      }

      if (prevBtn !== null) {
        prevBtn.disabled = walkthroughIndex < 0;
      }
      if (nextBtn !== null) {
        nextBtn.disabled = walkthroughIndex >= walkthroughSteps.length - 1;
      }
      render();
    };

    prevBtn?.addEventListener("click", () => {
      if (walkthroughIndex >= 0) {
        walkthroughIndex -= 1;
        updateWalkthroughView();
      }
    });

    nextBtn?.addEventListener("click", () => {
      if (walkthroughIndex < walkthroughSteps.length - 1) {
        walkthroughIndex += 1;
        updateWalkthroughView();
      }
    });

    updateWalkthroughView();
  };

  // --- Event Handlers ---

  const handleGridPointerDown = (event: PointerEvent): void => {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const cellEl = target.closest<HTMLButtonElement>("[data-cell-index]");
    if (cellEl === null) {
      return;
    }
    const idx = Number(cellEl.getAttribute("data-cell-index"));
    if (!Number.isInteger(idx)) {
      return;
    }

    isPointerDragging = true;
    const additive = event.shiftKey || event.ctrlKey || event.metaKey;
    store.selectCell(idx, additive);
    cellEl.focus();
  };

  const handleGridPointerMove = (event: PointerEvent): void => {
    if (!isPointerDragging) {
      return;
    }
    const hovered =
      typeof root.elementFromPoint === "function"
        ? root.elementFromPoint(event.clientX, event.clientY)
        : (event.target instanceof Element ? event.target : null);

    const cellEl = hovered?.closest<HTMLButtonElement>("[data-cell-index]") ?? null;
    if (cellEl === null) {
      return;
    }
    const idx = Number(cellEl.getAttribute("data-cell-index"));
    if (Number.isInteger(idx) && !store.selectedCells.has(idx)) {
      store.selectCell(idx, true);
    }
  };

  const handleGridPointerOver = (event: PointerEvent): void => {
    if (!isPointerDragging) {
      return;
    }
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const cellEl = target.closest<HTMLButtonElement>("[data-cell-index]");
    if (cellEl === null) {
      return;
    }
    const idx = Number(cellEl.getAttribute("data-cell-index"));
    if (Number.isInteger(idx) && !store.selectedCells.has(idx)) {
      store.selectCell(idx, true);
    }
  };

  const handlePointerEnd = (): void => {
    isPointerDragging = false;
  };

  const handleKeyDown = (event: KeyboardEvent): void => {
    if (isEditableFormTarget(event.target)) {
      return;
    }

    const key = event.key;
    const lower = key.toLowerCase();

    if ((event.ctrlKey || event.metaKey) && lower === "z") {
      event.preventDefault();
      clearStepOverlays();
      if (event.shiftKey) {
        store.redo();
      } else {
        store.undo();
      }
      return;
    }

    if ((event.ctrlKey || event.metaKey) && lower === "y") {
      event.preventDefault();
      clearStepOverlays();
      store.redo();
      return;
    }

    if (event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }

    if (key === "ArrowUp" || lower === "w") {
      event.preventDefault();
      store.moveFocus(-1, 0, event.shiftKey);
      cells[store.activeCell]?.focus();
      return;
    }
    if (key === "ArrowDown" || lower === "s") {
      event.preventDefault();
      store.moveFocus(1, 0, event.shiftKey);
      cells[store.activeCell]?.focus();
      return;
    }
    if (key === "ArrowLeft" || lower === "a") {
      event.preventDefault();
      store.moveFocus(0, -1, event.shiftKey);
      cells[store.activeCell]?.focus();
      return;
    }
    if (key === "ArrowRight" || lower === "d") {
      event.preventDefault();
      store.moveFocus(0, 1, event.shiftKey);
      cells[store.activeCell]?.focus();
      return;
    }

    if (key >= "1" && key <= "9") {
      event.preventDefault();
      clearStepOverlays();
      store.enterDigit(Number(key));
      return;
    }

    if (key === "Backspace" || key === "Delete" || key === "0") {
      event.preventDefault();
      clearStepOverlays();
      store.clearSelected();
      return;
    }

    if (lower === "p") {
      event.preventDefault();
      store.togglePencilMode();
    }
  };

  const handleVariantClick = (event: Event): void => {
    const btn = event.currentTarget;
    if (!(btn instanceof HTMLButtonElement)) {
      return;
    }
    const rawVariant = btn.getAttribute("data-variant-btn");
    if (rawVariant === "classic" || rawVariant === "killer") {
      clearStepOverlays();
      store.setVariant(rawVariant as PuzzleVariant);
    }
  };

  const handlePresetChange = (): void => {
    if (presetSelect === null) {
      return;
    }
    const presetId = presetSelect.value;
    if (presetId.length === 0) {
      return;
    }
    const preset = presets.find((p) => p.id === presetId);
    if (preset !== undefined) {
      cancelActivePoll();
      clearStepOverlays();
      store.loadPreset(preset);
      showToast(`Loaded "${preset.name}".`, "info", root);
    }
  };

  const handleCreateCage = (): void => {
    const rawSum = cageSumInput?.value.trim() ?? "";
    const targetSum = Number(rawSum);
    if (rawSum.length === 0 || !Number.isInteger(targetSum)) {
      showToast("Enter a valid integer target sum for the cage.", "error", root);
      return;
    }
    const result = store.createCageFromSelection(targetSum);
    if (!result.ok) {
      showToast(result.error, "error", root);
      return;
    }
    if (cageSumInput !== null) {
      cageSumInput.value = "";
    }
    showToast(`Created ${String(result.cage.cells.length)}-cell cage (sum ${String(targetSum)}).`, "success", root);
  };

  const handleDeleteCage = (): void => {
    const deleted = store.deleteCageAt(store.activeCell);
    if (!deleted) {
      showToast("No Killer cage found at the selected cell.", "info", root);
    }
  };

  const handleAutofillCages = (): void => {
    const count = store.autoFillRemainingSingleCages();
    showToast(
      count > 0
        ? `Added ${String(count)} single-cell cage${count === 1 ? "" : "s"}.`
        : "All 81 cells are already assigned to cages.",
      "info",
      root,
    );
  };

  const handleClearCages = (): void => {
    store.clearCages();
  };

  const handleDigitKeyClick = (event: Event): void => {
    const btn = event.currentTarget;
    if (!(btn instanceof HTMLButtonElement)) {
      return;
    }
    const digit = Number(btn.getAttribute("data-digit-key"));
    if (Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE) {
      clearStepOverlays();
      store.enterDigit(digit);
    }
  };

  const handleClearKeyClick = (): void => {
    clearStepOverlays();
    store.clearSelected();
  };

  const handlePencilToggleClick = (): void => {
    store.togglePencilMode();
  };

  const handleUndoClick = (): void => {
    clearStepOverlays();
    store.undo();
  };

  const handleRedoClick = (): void => {
    clearStepOverlays();
    store.redo();
  };

  const handleClearBoardClick = (): void => {
    cancelActivePoll();
    clearStepOverlays();
    store.clearBoard();
  };

  const handleSolveClick = (): void => {
    if (solveBtn === null || solveResultPanel === null) {
      return;
    }
    cancelActivePoll();
    clearStepOverlays();
    solveBtn.setAttribute("aria-busy", "true");
    solveBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const html = await fetchPartial(solveUrl, {
          method: "POST",
          body: JSON.stringify(store.toPayload()),
          headers: { "Content-Type": "application/json" },
        });
        if (isDisposed) {
          return;
        }
        swapPartial(solveResultPanel, html);
        hydrateSolveResultPanel(0);
      } catch (error: unknown) {
        if (isDisposed) {
          return;
        }
        if (error instanceof PartialRequestError && error.responseText.trim().length > 0) {
          swapPartial(solveResultPanel, error.responseText);
        }
        const message =
          error instanceof PartialRequestError
            ? `Solve request failed (${String(error.status)}).`
            : "Network error while contacting solver.";
        showToast(message, "error", root);
      } finally {
        if (!isDisposed) {
          solveBtn.removeAttribute("aria-busy");
          solveBtn.disabled = false;
        }
      }
    })();
  };

  const handleHintRequest = (hintMode: "next" | "walkthrough"): void => {
    const triggerBtn = hintMode === "next" ? hintBtn : walkthroughBtn;
    if (triggerBtn === null || hintResultPanel === null) {
      return;
    }
    clearStepOverlays();
    triggerBtn.setAttribute("aria-busy", "true");
    triggerBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const html = await fetchPartial(hintUrl, {
          method: "POST",
          body: JSON.stringify({ ...store.toPayload(), hint_mode: hintMode }),
          headers: { "Content-Type": "application/json" },
        });
        if (isDisposed) {
          return;
        }
        swapPartial(hintResultPanel, html);
        if (hintMode === "next") {
          hydrateHintPanel();
        } else {
          hydrateWalkthroughPanel();
        }
      } catch (error: unknown) {
        if (isDisposed) {
          return;
        }
        if (error instanceof PartialRequestError && error.responseText.trim().length > 0) {
          swapPartial(hintResultPanel, error.responseText);
        }
        const message =
          error instanceof PartialRequestError
            ? `Hint request failed (${String(error.status)}).`
            : "Network error while requesting hint.";
        showToast(message, "error", root);
      } finally {
        if (!isDisposed) {
          triggerBtn.removeAttribute("aria-busy");
          triggerBtn.disabled = false;
        }
      }
    })();
  };

  const handleHintClick = (): void => {
    handleHintRequest("next");
  };

  const handleWalkthroughClick = (): void => {
    handleHintRequest("walkthrough");
  };

  // Attach listeners
  gridEl.addEventListener("pointerdown", handleGridPointerDown);
  gridEl.addEventListener("pointermove", handleGridPointerMove);
  gridEl.addEventListener("pointerover", handleGridPointerOver);
  root.addEventListener("pointerup", handlePointerEnd);
  root.addEventListener("pointercancel", handlePointerEnd);
  workspace.addEventListener("keydown", handleKeyDown);

  for (const btn of variantButtons) {
    btn.addEventListener("click", handleVariantClick);
  }
  presetSelect?.addEventListener("change", handlePresetChange);
  createCageBtn?.addEventListener("click", handleCreateCage);
  deleteCageBtn?.addEventListener("click", handleDeleteCage);
  autofillCagesBtn?.addEventListener("click", handleAutofillCages);
  clearCagesBtn?.addEventListener("click", handleClearCages);

  for (const btn of digitKeyButtons) {
    btn.addEventListener("click", handleDigitKeyClick);
  }
  clearKeyBtn?.addEventListener("click", handleClearKeyClick);
  pencilToggleBtn?.addEventListener("click", handlePencilToggleClick);
  undoBtn?.addEventListener("click", handleUndoClick);
  redoBtn?.addEventListener("click", handleRedoClick);
  clearBoardBtn?.addEventListener("click", handleClearBoardClick);
  solveBtn?.addEventListener("click", handleSolveClick);
  hintBtn?.addEventListener("click", handleHintClick);
  walkthroughBtn?.addEventListener("click", handleWalkthroughClick);

  const unsubscribeStore = store.subscribe(render);
  render();

  return (): void => {
    isDisposed = true;
    cancelActivePoll();
    unsubscribeStore();
    cleanupDrawer?.();

    gridEl.removeEventListener("pointerdown", handleGridPointerDown);
    gridEl.removeEventListener("pointermove", handleGridPointerMove);
    gridEl.removeEventListener("pointerover", handleGridPointerOver);
    root.removeEventListener("pointerup", handlePointerEnd);
    root.removeEventListener("pointercancel", handlePointerEnd);
    workspace.removeEventListener("keydown", handleKeyDown);

    for (const btn of variantButtons) {
      btn.removeEventListener("click", handleVariantClick);
    }
    presetSelect?.removeEventListener("change", handlePresetChange);
    createCageBtn?.removeEventListener("click", handleCreateCage);
    deleteCageBtn?.removeEventListener("click", handleDeleteCage);
    autofillCagesBtn?.removeEventListener("click", handleAutofillCages);
    clearCagesBtn?.removeEventListener("click", handleClearCages);

    for (const btn of digitKeyButtons) {
      btn.removeEventListener("click", handleDigitKeyClick);
    }
    clearKeyBtn?.removeEventListener("click", handleClearKeyClick);
    pencilToggleBtn?.removeEventListener("click", handlePencilToggleClick);
    undoBtn?.removeEventListener("click", handleUndoClick);
    redoBtn?.removeEventListener("click", handleRedoClick);
    clearBoardBtn?.removeEventListener("click", handleClearBoardClick);
    solveBtn?.removeEventListener("click", handleSolveClick);
    hintBtn?.removeEventListener("click", handleHintClick);
    walkthroughBtn?.removeEventListener("click", handleWalkthroughClick);
  };
}
