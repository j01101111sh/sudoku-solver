/**
 * CSP-safe DOM controllers for the interactive Sudoku & Killer Sudoku workspace
 * and the Killer Cage Combination Calculator.
 *
 * Strictly uses CSS classes and `DOMParser`-sanitized partial swaps — zero
 * inline `style` mutations, zero `innerHTML`, and zero executable `<script>` tags.
 */

import {
  CSRF_COOKIE_NAME,
  CSRF_HEADER,
  fetchPartial,
  getCookie,
  requestPartial,
  showToast,
  swapPartial,
} from "../partials";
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
  computeAutoCandidates,
  formatElapsedTime,
  isEntryMistake,
  isVictoryState,
  loadPlayProgress,
  prunePeerPencilMarks,
  savePlayProgress,
  type MistakeMode,
  type WorkspaceMode,
} from "./playEngine";
import {
  BOARD_SIZE,
  BOX_SIZE,
  CELL_COUNT,
  type CellOrigin,
  type KillerCage,
  type OcrExtractionPayload,
  type PencilMode,
  type PresetCagePayload,
  type PresetPuzzle,
  type PuzzleVariant,
  type SolveStepPayload,
  type VariantModifier,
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

/** Expected JSON payload embedded in `#initial-puzzle-data` or returned by `/play/new/`. */
interface InitialPuzzlePayload {
  readonly slug?: string | null;
  readonly variant: PuzzleVariant;
  readonly difficulty?: string;
  readonly grid: string;
  readonly cages?: readonly PresetCagePayload[];
  readonly modifiers?: readonly VariantModifier[];
  readonly solution?: string | null;
  readonly daily_challenge_id?: number | null;
  readonly print_url?: string | null;
  readonly share_url?: string | null;
}

/** Expected JSON response from `POST /import/`. */
interface ImportResponseJson {
  readonly variant?: PuzzleVariant;
  readonly grid?: string;
  readonly cages?: readonly PresetCagePayload[];
  readonly modifiers?: readonly VariantModifier[];
  readonly error?: string;
  readonly details?: readonly string[];
}

/** Expected JSON response from `POST /share/`. */
interface ShareResponseJson {
  readonly slug?: string;
  readonly share_url?: string;
  readonly print_url?: string;
  readonly error?: string;
}

/** Expected JSON response from `POST /daily/submit/`. */
interface DailySubmitResponseJson {
  readonly verified?: boolean;
  readonly current_streak?: number;
  readonly longest_streak?: number;
  readonly error?: string;
}

/**
 * Sends a CSRF-authenticated JSON `POST` request and safely parses the JSON response.
 *
 * @param url - Target endpoint URL.
 * @param body - Serializable JSON request body.
 * @param root - Document used to read Django's CSRF cookie.
 * @returns Response status metadata and parsed JSON body (or `null`).
 */
async function postJson<T>(
  url: string,
  body: unknown,
  root: Document,
): Promise<{ readonly ok: boolean; readonly status: number; readonly data: T | null }> {
  const headers = new Headers({
    "Content-Type": "application/json",
    Accept: "application/json",
  });
  const csrfToken = getCookie(CSRF_COOKIE_NAME, root.cookie);
  if (csrfToken !== null && csrfToken.length > 0) {
    headers.set(CSRF_HEADER, csrfToken);
  }

  const response = await fetch(url, {
    method: "POST",
    headers,
    credentials: "same-origin",
    body: JSON.stringify(body),
  });

  let data: T | null = null;
  try {
    data = (await response.json()) as T;
  } catch {
    data = null;
  }

  return { ok: response.ok, status: response.status, data };
}

/**
 * Attempts to write `text` to the system clipboard, returning `false` if unavailable
 * or denied by browser permissions.
 *
 * @param text - Plain text to copy.
 * @returns `true` if `navigator.clipboard.writeText` succeeded, otherwise `false`.
 */
async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard !== undefined &&
      typeof navigator.clipboard.writeText === "function"
    ) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    return false;
  }
  return false;
}

/**
 * Sets a {@link BoardStore}'s active pencil mode to `target` without toggling it off.
 *
 * @param store - Target board store.
 * @param target - Desired {@link PencilMode}.
 */
function setStorePencilMode(store: BoardStore, target: PencilMode): void {
  if (store.pencilMode !== target) {
    store.togglePencilMode(target);
  }
}

/**
 * Type guard checking whether a string is a supported {@link MistakeMode}.
 *
 * @param value - Candidate mistake mode string.
 * @returns `true` if `value` is `"off"`, `"conflicts"`, or `"solution"`.
 */
function isMistakeModeValue(value: string): value is MistakeMode {
  return value === "off" || value === "conflicts" || value === "solution";
}

/**
 * Type guard checking whether a string is a supported {@link VariantModifier}.
 *
 * @param value - Candidate variant modifier string.
 * @returns `true` if `value` is `"diagonal"`, `"anti_knight"`, or `"anti_king"`.
 */
function isVariantModifier(value: string): value is VariantModifier {
  return value === "diagonal" || value === "anti_knight" || value === "anti_king";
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
 * Normalizes an untrusted URL string into a safe, same-origin, root-relative path.
 *
 * Used before assigning server- or DOM-provided URLs to `href` attributes so that
 * `javascript:`, `data:`, protocol-relative, and cross-origin URLs can never be
 * injected. Each path segment is re-encoded with `encodeURIComponent`, and any
 * query string or fragment is dropped.
 *
 * @param raw - Untrusted URL or path (e.g. `"/p/abc123/print/"`).
 * @param origin - Origin the URL must resolve to; defaults to the current page origin.
 * @returns Root-relative path such as `"/p/abc123/print/"`, or `null` when unsafe or invalid.
 */
export function toSafeSameOriginPath(
  raw: string,
  origin: string = window.location.origin,
): string | null {
  let parsed: URL;
  try {
    parsed = new URL(raw, origin);
  } catch {
    return null;
  }
  if (
    (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
    parsed.origin !== origin
  ) {
    return null;
  }

  let safePath: string;
  try {
    safePath = parsed.pathname
      .split("/")
      .map((segment) => encodeURIComponent(decodeURIComponent(segment)))
      .join("/");
  } catch {
    // Malformed percent-encoding in a segment
    return null;
  }

  // Reject protocol-relative results ("//host/...") which would leave the origin
  if (!safePath.startsWith("/") || safePath.startsWith("//")) {
    return null;
  }
  return safePath;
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

/** Snapshot of cell attributes used to build a screen-reader `aria-label`. */
export interface CellAriaState {
  readonly row: number;
  readonly col: number;
  readonly value: number;
  readonly origin: CellOrigin;
  readonly cornerNotes: ReadonlySet<number>;
  readonly centerNotes: ReadonlySet<number>;
  readonly isConflict: boolean;
  readonly isMistake: boolean;
  readonly isLowConfidence: boolean;
  readonly cage: KillerCage | null;
}

/** Shared empty note set used when building cell ARIA labels. */
const EMPTY_NOTE_SET: ReadonlySet<number> = new Set<number>();

/**
 * Builds a concise, descriptive screen-reader `aria-label` for a Sudoku grid cell,
 * announcing coordinates, value or pencil marks (or `"empty"`), given/conflict/
 * low-confidence status, and Killer cage membership & target sum.
 *
 * @param state - Current cell state snapshot.
 * @returns Descriptive ARIA label string.
 */
export function buildCellAriaLabel(state: CellAriaState): string {
  const parts: string[] = [
    `Row ${String(state.row + 1)} Column ${String(state.col + 1)}`,
  ];

  if (state.value !== 0) {
    if (state.origin === "given") {
      parts.push(`given ${String(state.value)}`);
    } else if (state.origin === "solved") {
      parts.push(`solved ${String(state.value)}`);
    } else {
      parts.push(`value ${String(state.value)}`);
    }
  } else {
    parts.push("empty");
    if (state.cornerNotes.size > 0) {
      const sorted = Array.from(state.cornerNotes)
        .sort((a, b) => a - b)
        .join(" ");
      parts.push(`corner pencil marks ${sorted}`);
    }
    if (state.centerNotes.size > 0) {
      const sorted = Array.from(state.centerNotes)
        .sort((a, b) => a - b)
        .join(" ");
      parts.push(`center pencil marks ${sorted}`);
    }
  }

  if (state.isConflict) {
    parts.push("conflict");
  } else if (state.isMistake) {
    parts.push("mistake");
  }

  if (state.isLowConfidence) {
    parts.push("low confidence");
  }

  if (state.cage !== null) {
    const count = state.cage.cells.length;
    parts.push(
      `Cage sum ${String(state.cage.targetSum)} with ${String(count)} cell${count === 1 ? "" : "s"}`,
    );
  }

  return parts.join(", ");
}

/**
 * Ensures `[data-sudoku-grid]` contains 81 interactive `<button role="gridcell">`
 * elements with required ARIA grid/row/column attributes, `data-cell-*`, and
 * box-border classes, hydrating server-rendered cells when present or creating them if empty.
 *
 * @param gridEl - Grid container element.
 * @returns Ordered 81-element array of cell button elements.
 */
function hydrateGridCells(gridEl: HTMLElement): HTMLButtonElement[] {
  if (!gridEl.hasAttribute("role")) {
    gridEl.setAttribute("role", "grid");
  }
  if (!gridEl.hasAttribute("aria-label")) {
    gridEl.setAttribute("aria-label", "9 by 9 Sudoku board");
  }
  gridEl.setAttribute("aria-rowcount", String(BOARD_SIZE));
  gridEl.setAttribute("aria-colcount", String(BOARD_SIZE));

  const existing = Array.from(
    gridEl.querySelectorAll<HTMLButtonElement>("[data-cell-index]"),
  );

  let cells: HTMLButtonElement[];
  if (existing.length === CELL_COUNT) {
    cells = existing.sort(
      (a, b) => Number(a.getAttribute("data-cell-index")) - Number(b.getAttribute("data-cell-index")),
    );
    const existingRows = Array.from(gridEl.querySelectorAll<HTMLElement>('[role="row"]'));
    for (let r = 0; r < existingRows.length; r += 1) {
      existingRows[r]?.setAttribute("aria-rowindex", String(r + 1));
    }
  } else {
    const doc = gridEl.ownerDocument;
    cells = [];
    const fragment = doc.createDocumentFragment();
    for (let row = 0; row < BOARD_SIZE; row += 1) {
      const rowWrapper = doc.createElement("div");
      rowWrapper.setAttribute("role", "row");
      rowWrapper.setAttribute("aria-rowindex", String(row + 1));
      rowWrapper.classList.add("contents");
      for (let col = 0; col < BOARD_SIZE; col += 1) {
        const idx = coordToIndex(row, col);
        const btn = doc.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", "gridcell");
        btn.setAttribute("data-cell-index", String(idx));
        btn.setAttribute("data-cell-row", String(row));
        btn.setAttribute("data-cell-col", String(col));
        btn.setAttribute("aria-rowindex", String(row + 1));
        btn.setAttribute("aria-colindex", String(col + 1));
        btn.setAttribute("aria-label", `Row ${String(row + 1)} Column ${String(col + 1)}, empty`);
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
    cell.setAttribute("role", "gridcell");
    cell.setAttribute("aria-rowindex", String(row + 1));
    cell.setAttribute("aria-colindex", String(col + 1));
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
  const importUrl = workspace.getAttribute("data-import-url") ?? "/import/";
  const ocrUploadUrl = workspace.getAttribute("data-ocr-upload-url") ?? "/import/ocr/";
  const shareUrl = workspace.getAttribute("data-share-url") ?? "/share/";
  const newGameUrl = workspace.getAttribute("data-new-game-url") ?? "/play/new/";
  const dailySubmitUrl = workspace.getAttribute("data-daily-submit-url") ?? "/daily/submit/";

  const presets = readJsonScript<PresetPuzzle[]>(root, "puzzle-presets-data") ?? [];
  const variantButtons = Array.from(
    workspace.querySelectorAll<HTMLButtonElement>("[data-variant-btn]"),
  );
  const modifierCheckboxes = Array.from(
    workspace.querySelectorAll<HTMLInputElement>("[data-modifier-toggle]"),
  );
  const modeButtons = Array.from(workspace.querySelectorAll<HTMLButtonElement>("[data-mode-btn]"));
  const playControls = workspace.querySelector<HTMLElement>("[data-play-controls]");
  const playTimerEl = workspace.querySelector<HTMLElement>("[data-play-timer]");
  const timerPauseBtn = workspace.querySelector<HTMLButtonElement>("[data-timer-pause-btn]");
  const mistakeModeSelect = workspace.querySelector<HTMLSelectElement>(
    "[data-mistake-mode-select]",
  );
  const autoCleanNotesCheckbox = workspace.querySelector<HTMLInputElement>(
    "[data-auto-clean-notes]",
  );
  const autoCandidatesBtn = workspace.querySelector<HTMLButtonElement>(
    "[data-auto-candidates-btn]",
  );
  const newGameDifficultySelect = workspace.querySelector<HTMLSelectElement>(
    "[data-new-game-difficulty]",
  );
  const newGameBtn = workspace.querySelector<HTMLButtonElement>("[data-new-game-btn]");

  const openImportBtn = workspace.querySelector<HTMLButtonElement>("[data-open-import-btn]");
  const importModal = workspace.querySelector<HTMLElement>("[data-import-modal]");
  const importTextarea = workspace.querySelector<HTMLTextAreaElement>("[data-import-textarea]");
  const importSubmitBtn = workspace.querySelector<HTMLButtonElement>("[data-import-submit-btn]");
  const importErrorEl = workspace.querySelector<HTMLElement>("[data-import-error]");
  const closeImportBtn = workspace.querySelector<HTMLButtonElement>("[data-close-import-btn]");

  const ocrUploadForm = workspace.querySelector<HTMLFormElement>("[data-ocr-upload-form]");
  const ocrFileInput =
    ocrUploadForm?.querySelector<HTMLInputElement>("[data-ocr-file-input]") ??
    workspace.querySelector<HTMLInputElement>("[data-ocr-file-input]");
  const ocrUploadBtn =
    ocrUploadForm?.querySelector<HTMLButtonElement>("[data-ocr-upload-btn]") ??
    workspace.querySelector<HTMLButtonElement>("[data-ocr-upload-btn]");
  const ocrResultPanel = root.getElementById("ocr-result-panel");

  const exportStringBtn = workspace.querySelector<HTMLButtonElement>("[data-export-string-btn]");
  const exportJsonBtn = workspace.querySelector<HTMLButtonElement>("[data-export-json-btn]");
  const shareBtn = workspace.querySelector<HTMLButtonElement>("[data-share-btn]");
  const shareOutputEl = workspace.querySelector<HTMLElement>("[data-share-output]");
  const printLinkEl = workspace.querySelector<HTMLAnchorElement>("[data-print-link]");

  const victoryModal = workspace.querySelector<HTMLElement>("[data-victory-modal]");
  const victoryTimeEl = workspace.querySelector<HTMLElement>("[data-victory-time]");
  const victoryHintsEl = workspace.querySelector<HTMLElement>("[data-victory-hints]");
  const victoryMistakesEl = workspace.querySelector<HTMLElement>("[data-victory-mistakes]");
  const victoryCloseBtn = workspace.querySelector<HTMLButtonElement>("[data-victory-close]");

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
  const a11yStatusEl =
    workspace.querySelector<HTMLElement>("[data-a11y-status]") ??
    root.getElementById("workspace-live-region");
  const killerStatusEl = workspace.querySelector<HTMLElement>("[data-killer-status]");

  for (const panel of [solveResultPanel, hintResultPanel, ocrResultPanel]) {
    if (panel !== null && !panel.hasAttribute("aria-live")) {
      panel.setAttribute("aria-live", "polite");
    }
  }

  const announce = (message: string, options?: { readonly killer?: boolean }): void => {
    if (a11yStatusEl !== null) {
      a11yStatusEl.textContent = message;
    }
    if (options?.killer === true && killerStatusEl !== null) {
      killerStatusEl.textContent = message;
    }
  };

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
  let ocrPollTimerId: ReturnType<typeof setTimeout> | null = null;
  let ocrPollAbortController: AbortController | null = null;

  // Epic 5 Play Mode & session state
  const rawInitialMode = workspace.getAttribute("data-initial-mode");
  let workspaceMode: WorkspaceMode = rawInitialMode === "play" ? "play" : "solver";
  let activeSlug: string | null = null;
  let activeSolution81: string | null = null;
  let activeDailyChallengeId: number | null = null;
  let elapsedSeconds = 0;
  let hintsUsed = 0;
  let mistakesCount = 0;
  let mistakeMode: MistakeMode =
    mistakeModeSelect !== null && isMistakeModeValue(mistakeModeSelect.value)
      ? mistakeModeSelect.value
      : "conflicts";
  let autoCleanNotes = autoCleanNotesCheckbox !== null ? autoCleanNotesCheckbox.checked : true;
  let completed = false;
  let isTimerPaused = false;
  let playTimerId: ReturnType<typeof setInterval> | null = null;

  const updateTimerDisplay = (): void => {
    if (playTimerEl !== null) {
      playTimerEl.textContent = formatElapsedTime(elapsedSeconds);
    }
  };

  const persistPlayProgress = (): void => {
    if (workspaceMode !== "play" || activeSlug === null || activeSlug.length === 0) {
      return;
    }
    savePlayProgress({
      slug: activeSlug,
      values: [...store.values],
      cornerNotes: store.cornerNotes.map((set) => Array.from(set).sort((a, b) => a - b)),
      centerNotes: store.centerNotes.map((set) => Array.from(set).sort((a, b) => a - b)),
      elapsedSeconds,
      hintsUsed,
      mistakesCount,
      mistakeMode,
      autoCleanNotes,
      completed,
      updatedAt: Date.now(),
    });
  };

  const stopPlayTimer = (): void => {
    if (playTimerId !== null) {
      clearInterval(playTimerId);
      playTimerId = null;
    }
  };

  const startPlayTimer = (): void => {
    if (
      playTimerId !== null ||
      workspaceMode !== "play" ||
      isTimerPaused ||
      completed ||
      isDisposed
    ) {
      return;
    }
    playTimerId = setInterval(() => {
      if (isDisposed || workspaceMode !== "play" || isTimerPaused || completed) {
        stopPlayTimer();
        return;
      }
      elapsedSeconds += 1;
      updateTimerDisplay();
      if (elapsedSeconds % 5 === 0) {
        persistPlayProgress();
      }
    }, 1000);
  };

  const syncPlayControlsUi = (): void => {
    for (const btn of modeButtons) {
      const btnMode = btn.getAttribute("data-mode-btn");
      const active = btnMode === workspaceMode;
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.classList.toggle("bg-indigo-600", active);
      btn.classList.toggle("text-white", active);
    }
    if (playControls !== null) {
      playControls.classList.toggle("hidden", workspaceMode !== "play");
    }
    if (timerPauseBtn !== null) {
      timerPauseBtn.setAttribute("aria-pressed", isTimerPaused ? "true" : "false");
      timerPauseBtn.textContent = isTimerPaused ? "Resume" : "Pause";
    }
    if (mistakeModeSelect !== null) {
      mistakeModeSelect.value = mistakeMode;
    }
    if (autoCleanNotesCheckbox !== null) {
      autoCleanNotesCheckbox.checked = autoCleanNotes;
    }
    updateTimerDisplay();
  };

  const applyNotesDiffToStore = (
    targetCorner: readonly ReadonlySet<number>[],
    targetCenter: readonly ReadonlySet<number>[],
  ): void => {
    const prevSelection = store.selectedCells;
    const prevActive = store.activeCell;
    const prevMode = store.pencilMode;

    for (let d = 1; d <= BOARD_SIZE; d += 1) {
      const cornerToAdd: number[] = [];
      const cornerToRemove: number[] = [];
      const centerToAdd: number[] = [];
      const centerToRemove: number[] = [];

      for (let idx = 0; idx < CELL_COUNT; idx += 1) {
        if ((store.values[idx] ?? 0) !== 0 || store.origins[idx] === "given") {
          continue;
        }
        const curCornerHas = store.cornerNotes[idx]?.has(d) === true;
        const wantCornerHas = targetCorner[idx]?.has(d) === true;
        if (wantCornerHas && !curCornerHas) {
          cornerToAdd.push(idx);
        } else if (!wantCornerHas && curCornerHas) {
          cornerToRemove.push(idx);
        }

        const curCenterHas = store.centerNotes[idx]?.has(d) === true;
        const wantCenterHas = targetCenter[idx]?.has(d) === true;
        if (wantCenterHas && !curCenterHas) {
          centerToAdd.push(idx);
        } else if (!wantCenterHas && curCenterHas) {
          centerToRemove.push(idx);
        }
      }

      if (cornerToAdd.length > 0) {
        setStorePencilMode(store, "corner");
        store.selectRange(cornerToAdd);
        store.enterDigit(d);
      }
      if (cornerToRemove.length > 0) {
        setStorePencilMode(store, "corner");
        store.selectRange(cornerToRemove);
        store.enterDigit(d);
      }
      if (centerToAdd.length > 0) {
        setStorePencilMode(store, "center");
        store.selectRange(centerToAdd);
        store.enterDigit(d);
      }
      if (centerToRemove.length > 0) {
        setStorePencilMode(store, "center");
        store.selectRange(centerToRemove);
        store.enterDigit(d);
      }
    }

    setStorePencilMode(store, prevMode);
    if (prevSelection.size > 1) {
      store.selectRange(prevSelection);
    }
    store.selectCell(prevActive, prevSelection.size > 1);
  };

  const triggerVictoryIfSolved = (): void => {
    if (workspaceMode !== "play" || completed) {
      return;
    }
    if (!isVictoryState(store.values, activeSolution81, store.cages, store.variant)) {
      return;
    }

    completed = true;
    stopPlayTimer();
    persistPlayProgress();

    if (victoryTimeEl !== null) {
      victoryTimeEl.textContent = formatElapsedTime(elapsedSeconds);
    }
    if (victoryHintsEl !== null) {
      victoryHintsEl.textContent = String(hintsUsed);
    }
    if (victoryMistakesEl !== null) {
      victoryMistakesEl.textContent = String(mistakesCount);
    }
    victoryModal?.classList.remove("hidden");

    if (activeDailyChallengeId !== null) {
      const challengeId = activeDailyChallengeId;
      void (async (): Promise<void> => {
        try {
          const result = await postJson<DailySubmitResponseJson>(
            dailySubmitUrl,
            {
              daily_challenge_id: challengeId,
              grid: store.values.join(""),
              elapsed_seconds: elapsedSeconds,
              hints_used: hintsUsed,
              mistakes_count: mistakesCount,
            },
            root,
          );
          if (isDisposed) {
            return;
          }
          if (result.ok && result.data?.verified === true) {
            const streak = result.data.current_streak ?? 1;
            showToast(
              `Daily challenge verified! Current streak: ${String(streak)} day${streak === 1 ? "" : "s"}.`,
              "success",
              root,
            );
          } else {
            showToast("Could not verify daily challenge submission.", "error", root);
          }
        } catch {
          if (!isDisposed) {
            showToast("Network error while submitting daily challenge.", "error", root);
          }
        }
      })();
    }
  };

  const enterUserDigit = (digit: number): void => {
    const wasPencilNone = store.pencilMode === "none";
    const targetCells = Array.from(store.selectedCells).filter(
      (idx) => store.origins[idx] !== "given",
    );

    store.enterDigit(digit);

    if (wasPencilNone && targetCells.length > 0) {
      const conflictsAfterEntry = store.getConflictCells();
      const conflictedTarget = targetCells.find((idx) => conflictsAfterEntry.has(idx));
      if (conflictedTarget !== undefined) {
        const coord = indexToCoord(conflictedTarget);
        announce(
          `Conflict at Row ${String(coord.row + 1)} Column ${String(coord.col + 1)} with value ${String(digit)}.`,
        );
      }
    }

    if (workspaceMode !== "play") {
      return;
    }

    if (wasPencilNone && targetCells.length > 0) {
      if (autoCleanNotes) {
        let nextCorner: readonly ReadonlySet<number>[] = store.cornerNotes;
        let nextCenter: readonly ReadonlySet<number>[] = store.centerNotes;
        for (const idx of targetCells) {
          const pruned = prunePeerPencilMarks(idx, digit, store.cages, nextCorner, nextCenter);
          nextCorner = pruned.cornerNotes;
          nextCenter = pruned.centerNotes;
        }
        applyNotesDiffToStore(nextCorner, nextCenter);
      }

      if (mistakeMode !== "off") {
        for (const idx of targetCells) {
          if (isEntryMistake(idx, digit, store.values, store.cages, activeSolution81, mistakeMode)) {
            mistakesCount += 1;
          }
        }
      }

      triggerVictoryIfSolved();
    }

    persistPlayProgress();
  };

  const updateShareAndPrintLinks = (sharePath: string | null, printPath: string | null): void => {
    if (shareOutputEl !== null && sharePath !== null && sharePath.length > 0) {
      if (shareOutputEl instanceof HTMLInputElement) {
        shareOutputEl.value = sharePath;
      } else {
        shareOutputEl.textContent = sharePath;
      }
      shareOutputEl.classList.remove("hidden");
    }
    // printPath may originate from DOM-embedded JSON, so only same-origin paths reach href
    const safePrintPath = printPath !== null ? toSafeSameOriginPath(printPath) : null;
    if (printLinkEl !== null && safePrintPath !== null) {
      printLinkEl.href = safePrintPath;
      printLinkEl.classList.remove("hidden");
    }
  };

  const loadPuzzlePayload = (
    payload: InitialPuzzlePayload,
    options?: { readonly restoreSaved?: boolean },
  ): void => {
    const presetPayload: PresetPuzzle = {
      id: payload.slug ?? "puzzle",
      name: payload.slug ?? "Puzzle",
      variant: payload.variant,
      difficulty: payload.difficulty ?? "medium",
      grid: payload.grid,
      cages: payload.cages ?? [],
      ...(payload.modifiers !== undefined ? { modifiers: payload.modifiers } : {}),
    };
    store.loadPreset(presetPayload);

    activeSlug = payload.slug ?? null;
    activeSolution81 = payload.solution ?? null;
    activeDailyChallengeId = payload.daily_challenge_id ?? null;
    elapsedSeconds = 0;
    hintsUsed = 0;
    mistakesCount = 0;
    completed = false;
    isTimerPaused = false;
    victoryModal?.classList.add("hidden");

    updateShareAndPrintLinks(payload.share_url ?? null, payload.print_url ?? null);

    if (options?.restoreSaved === true && activeSlug !== null && activeSlug.length > 0) {
      const saved = loadPlayProgress(activeSlug);
      if (saved !== null) {
        setStorePencilMode(store, "none");
        for (let idx = 0; idx < CELL_COUNT; idx += 1) {
          const savedDigit = saved.values[idx] ?? 0;
          if (savedDigit >= 1 && savedDigit <= BOARD_SIZE && store.origins[idx] !== "given") {
            store.selectCell(idx);
            store.enterDigit(savedDigit);
          }
        }
        const savedCorner = saved.cornerNotes.map((arr) => new Set<number>(arr));
        const savedCenter = saved.centerNotes.map((arr) => new Set<number>(arr));
        applyNotesDiffToStore(savedCorner, savedCenter);
        store.selectCell(0);

        elapsedSeconds = saved.elapsedSeconds;
        hintsUsed = saved.hintsUsed;
        mistakesCount = saved.mistakesCount;
        mistakeMode = saved.mistakeMode;
        autoCleanNotes = saved.autoCleanNotes;
        completed = saved.completed;
      }
    }

    syncPlayControlsUi();
  };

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

  const cancelActiveOcrPoll = (): void => {
    if (ocrPollTimerId !== null) {
      clearTimeout(ocrPollTimerId);
      ocrPollTimerId = null;
    }
    if (ocrPollAbortController !== null) {
      ocrPollAbortController.abort();
      ocrPollAbortController = null;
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
    const activeModifiers = store.getModifiers();
    const isDiagonalEnabled = activeModifiers.has("diagonal");
    const lowConfidenceCells =
      walkthroughSnapshot !== null ? new Set<number>() : store.getLowConfidenceCells();

    // Killer cage geometry (borders, 4-color tints, top-left badges)
    const isKiller = store.variant === "killer";
    const cageBorders = isKiller ? computeCageBorders(store.cages) : null;
    const cageColors = isKiller ? assignCageColorIndices(store.cages, CAGE_PALETTE_SIZE) : null;
    const cellToCageId = new Map<number, number>();
    const cellToCage = new Map<number, KillerCage>();
    const topLeftSumByCell = new Map<number, number>();

    if (isKiller) {
      for (const cage of store.cages) {
        if (cage.cells.length > 0) {
          topLeftSumByCell.set(getCageTopLeftIndex(cage), cage.targetSum);
        }
        for (const cell of cage.cells) {
          const flatIdx = coordToIndex(cell.row, cell.col);
          cellToCageId.set(flatIdx, cage.id);
          cellToCage.set(flatIdx, cage);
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
      const isDiagonalCell = isDiagonalEnabled && (row === col || row + col === BOARD_SIZE - 1);
      const isLowConfidence = lowConfidenceCells.has(idx);
      const isConflict = conflicts.has(idx);

      cellEl.classList.toggle("cell-diagonal", isDiagonalCell);
      cellEl.classList.toggle("cell-selected", isSelected);
      cellEl.classList.toggle("cell-active", isActive);
      cellEl.classList.toggle("cell-peer", isPeer);
      cellEl.classList.toggle("cell-same-digit", isSameDigit);
      cellEl.classList.toggle("cell-low-confidence", isLowConfidence);
      const isMistake =
        workspaceMode === "play" &&
        mistakeMode !== "off" &&
        walkthroughSnapshot === null &&
        origin === "user" &&
        value !== 0 &&
        isEntryMistake(idx, value, store.values, store.cages, activeSolution81, mistakeMode);

      const isSolvedDisplay =
        origin === "solved" || (walkthroughSnapshot !== null && value !== 0 && origin === "empty");

      cellEl.classList.toggle("cell-conflict", isConflict);
      cellEl.classList.toggle("cell-mistake", isMistake);
      cellEl.classList.toggle("cell-given", origin === "given");
      cellEl.classList.toggle("cell-user", origin === "user");
      cellEl.classList.toggle("cell-solved", isSolvedDisplay);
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
      if (isConflict || isMistake) {
        cellEl.setAttribute("aria-invalid", "true");
      } else {
        cellEl.removeAttribute("aria-invalid");
      }
      cellEl.setAttribute(
        "aria-label",
        buildCellAriaLabel({
          row,
          col,
          value,
          origin: isSolvedDisplay ? "solved" : origin,
          cornerNotes: store.cornerNotes[idx] ?? EMPTY_NOTE_SET,
          centerNotes: store.centerNotes[idx] ?? EMPTY_NOTE_SET,
          isConflict,
          isMistake,
          isLowConfidence,
          cage: isKiller ? (cellToCage.get(idx) ?? null) : null,
        }),
      );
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
        badge.setAttribute("aria-hidden", "true");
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

    // Sync variant buttons, modifier checkboxes, and Killer controls visibility
    for (const btn of variantButtons) {
      const btnVariant = btn.getAttribute("data-variant-btn");
      const active = btnVariant === store.variant;
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.classList.toggle("bg-indigo-600", active);
      btn.classList.toggle("text-white", active);
    }

    for (const checkbox of modifierCheckboxes) {
      const rawMod = checkbox.getAttribute("data-modifier-toggle") ?? "";
      if (isVariantModifier(rawMod)) {
        checkbox.checked = activeModifiers.has(rawMod);
      }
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
      const pendingStatus = pendingEl.getAttribute("data-job-status")?.trim() ?? "pending";
      announce(`Solving puzzle in background (${pendingStatus}).`);
      const pollUrl = pendingEl.getAttribute("data-poll-url")?.trim() ?? "";
      if (pollUrl.length === 0 || attempt >= MAX_POLL_ATTEMPTS) {
        if (attempt >= MAX_POLL_ATTEMPTS) {
          const timeoutMsg = "Solving is still running in the background. Please try again shortly.";
          announce(timeoutMsg);
          showToast(timeoutMsg, "info", root);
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
            const errMsg = "Failed to check background solve status.";
            announce(errMsg);
            showToast(errMsg, "error", root);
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

    if (payload.solution_status === "solved_unique") {
      announce("Unique solution verified and applied to the board.");
    } else if (payload.solution_status === "solved_multiple") {
      announce("Multiple valid solutions found. Showing the first solution.");
    } else if (payload.solution_status === "unsolvable") {
      announce("No valid solution exists for the current puzzle.");
    } else if (typeof payload.error_message === "string" && payload.error_message.length > 0) {
      announce(payload.error_message);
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
    if (step !== null) {
      announce(`Hint ready: ${step.explanation}`);
    } else {
      const hintText = hintResultPanel.textContent?.trim() ?? "";
      if (hintText.length > 0) {
        announce(hintText);
      }
    }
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
        announce("Hint applied to board.");
        triggerVictoryIfSolved();
        persistPlayProgress();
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
        const stepLabel = `Step ${String(walkthroughSnapshot.stepIndex + 1)} / ${String(walkthroughSteps.length)}`;
        const stepExplanation = walkthroughSnapshot.activeStep?.explanation ?? "Step complete.";
        if (counterEl !== null) {
          counterEl.textContent = stepLabel;
        }
        if (explanationEl !== null) {
          explanationEl.textContent = stepExplanation;
        }
        announce(`${stepLabel}: ${stepExplanation}`);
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
      persistPlayProgress();
      return;
    }

    if ((event.ctrlKey || event.metaKey) && lower === "y") {
      event.preventDefault();
      clearStepOverlays();
      store.redo();
      persistPlayProgress();
      return;
    }

    if (event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }

    const moveAndAnnounce = (dRow: number, dCol: number): void => {
      event.preventDefault();
      store.moveFocus(dRow, dCol, event.shiftKey);
      cells[store.activeCell]?.focus();
      if (event.shiftKey) {
        const coord = indexToCoord(store.activeCell);
        const count = store.selectedCells.size;
        announce(
          `Row ${String(coord.row + 1)} Column ${String(coord.col + 1)} added to selection. ${String(count)} cell${count === 1 ? "" : "s"} selected.`,
          { killer: store.variant === "killer" },
        );
      }
    };

    if (key === "ArrowUp" || lower === "w") {
      moveAndAnnounce(-1, 0);
      return;
    }
    if (key === "ArrowDown" || lower === "s") {
      moveAndAnnounce(1, 0);
      return;
    }
    if (key === "ArrowLeft" || lower === "a") {
      moveAndAnnounce(0, -1);
      return;
    }
    if (key === "ArrowRight" || lower === "d") {
      moveAndAnnounce(0, 1);
      return;
    }

    const isGridOrWorkspaceTarget =
      event.target === workspace ||
      (event.target instanceof Element && gridEl.contains(event.target));

    if ((key === " " || event.code === "Space") && isGridOrWorkspaceTarget) {
      event.preventDefault();
      const activeIdx = store.activeCell;
      const coord = indexToCoord(activeIdx);
      const currentSelection = store.selectedCells;
      if (currentSelection.size > 1 && currentSelection.has(activeIdx)) {
        currentSelection.delete(activeIdx);
        store.selectRange(currentSelection);
        cells[store.activeCell]?.focus();
        const remaining = store.selectedCells.size;
        announce(
          `Removed Row ${String(coord.row + 1)} Column ${String(coord.col + 1)} from selection. ${String(remaining)} cell${remaining === 1 ? "" : "s"} selected.`,
          { killer: store.variant === "killer" },
        );
      } else {
        store.selectCell(activeIdx, true);
        const count = store.selectedCells.size;
        announce(
          `Row ${String(coord.row + 1)} Column ${String(coord.col + 1)} anchored in selection. ${String(count)} cell${count === 1 ? "" : "s"} selected.`,
          { killer: store.variant === "killer" },
        );
      }
      return;
    }

    if (lower === "c" && store.variant === "killer" && store.selectedCells.size >= 1) {
      event.preventDefault();
      if (cageSumInput !== null) {
        cageSumInput.focus();
        cageSumInput.select();
      }
      const count = store.selectedCells.size;
      announce(
        `Selected ${String(count)} cell${count === 1 ? "" : "s"} for Killer cage. Enter target sum and press Enter to create cage.`,
        { killer: true },
      );
      return;
    }

    if (key === "Escape") {
      if (importModal !== null && !importModal.classList.contains("hidden")) {
        event.preventDefault();
        importModal.classList.add("hidden");
        openImportBtn?.focus();
        return;
      }
      if (victoryModal !== null && !victoryModal.classList.contains("hidden")) {
        event.preventDefault();
        victoryModal.classList.add("hidden");
        return;
      }
      event.preventDefault();
      store.selectCell(store.activeCell, false);
      cells[store.activeCell]?.focus();
      announce("Selection cleared.", { killer: store.variant === "killer" });
      return;
    }

    if (key >= "1" && key <= "9") {
      event.preventDefault();
      clearStepOverlays();
      enterUserDigit(Number(key));
      return;
    }

    if (key === "Backspace" || key === "Delete" || key === "0") {
      event.preventDefault();
      clearStepOverlays();
      store.clearSelected();
      persistPlayProgress();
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
      activeSlug = preset.id;
      activeSolution81 = null;
      activeDailyChallengeId = null;
      elapsedSeconds = 0;
      hintsUsed = 0;
      mistakesCount = 0;
      completed = false;
      isTimerPaused = false;
      victoryModal?.classList.add("hidden");
      syncPlayControlsUi();
      showToast(`Loaded "${preset.name}".`, "info", root);
    }
  };

  const createCageFromInput = (): boolean => {
    const rawSum = cageSumInput?.value.trim() ?? "";
    const targetSum = Number(rawSum);
    if (rawSum.length === 0 || !Number.isInteger(targetSum)) {
      const errMsg = "Enter a valid integer target sum for the cage.";
      announce(errMsg, { killer: true });
      showToast(errMsg, "error", root);
      return false;
    }
    const result = store.createCageFromSelection(targetSum);
    if (!result.ok) {
      announce(result.error, { killer: true });
      showToast(result.error, "error", root);
      return false;
    }
    if (cageSumInput !== null) {
      cageSumInput.value = "";
    }
    const successMsg = `Created ${String(result.cage.cells.length)}-cell cage (sum ${String(targetSum)}).`;
    announce(successMsg, { killer: true });
    showToast(successMsg, "success", root);
    return true;
  };

  const handleCreateCage = (): void => {
    createCageFromInput();
  };

  const handleCageSumKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Enter") {
      event.preventDefault();
      if (createCageFromInput()) {
        cells[store.activeCell]?.focus();
      }
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      if (cageSumInput !== null) {
        cageSumInput.value = "";
      }
      store.selectCell(store.activeCell, false);
      cells[store.activeCell]?.focus();
      announce("Cage creation cancelled. Selection cleared.", { killer: true });
    }
  };

  const handleDeleteCage = (): void => {
    const deleted = store.deleteCageAt(store.activeCell);
    if (!deleted) {
      const msg = "No Killer cage found at the selected cell.";
      announce(msg, { killer: true });
      showToast(msg, "info", root);
      return;
    }
    announce("Deleted Killer cage.", { killer: true });
  };

  const handleAutofillCages = (): void => {
    const count = store.autoFillRemainingSingleCages();
    const msg =
      count > 0
        ? `Added ${String(count)} single-cell cage${count === 1 ? "" : "s"}.`
        : "All 81 cells are already assigned to cages.";
    announce(msg, { killer: true });
    showToast(msg, "info", root);
  };

  const handleClearCages = (): void => {
    store.clearCages();
    announce("Cleared all Killer cages.", { killer: true });
  };

  const handleDigitKeyClick = (event: Event): void => {
    const btn = event.currentTarget;
    if (!(btn instanceof HTMLButtonElement)) {
      return;
    }
    const digit = Number(btn.getAttribute("data-digit-key"));
    if (Number.isInteger(digit) && digit >= 1 && digit <= BOARD_SIZE) {
      clearStepOverlays();
      enterUserDigit(digit);
    }
  };

  const handleClearKeyClick = (): void => {
    clearStepOverlays();
    store.clearSelected();
    persistPlayProgress();
  };

  const handlePencilToggleClick = (): void => {
    store.togglePencilMode();
  };

  const handleUndoClick = (): void => {
    clearStepOverlays();
    store.undo();
    persistPlayProgress();
  };

  const handleRedoClick = (): void => {
    clearStepOverlays();
    store.redo();
    persistPlayProgress();
  };

  const handleClearBoardClick = (): void => {
    cancelActivePoll();
    cancelActiveOcrPoll();
    clearStepOverlays();
    store.clearBoard();
    persistPlayProgress();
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
        const result = await requestPartial(solveUrl, {
          method: "POST",
          body: JSON.stringify(store.toPayload()),
          headers: { "Content-Type": "application/json" },
        });
        if (isDisposed) {
          return;
        }
        if (result.ok) {
          swapPartial(solveResultPanel, result.html);
          hydrateSolveResultPanel(0);
        } else {
          // Error partials (e.g. validation banners) are rendered server-side.
          if (result.html.trim().length > 0) {
            swapPartial(solveResultPanel, result.html);
          }
          const message = `Solve request failed (${String(result.status)}).`;
          showToast(message, "error", root);
        }
      } catch {
        if (isDisposed) {
          return;
        }
        const message = "Network error while contacting solver.";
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
    if (workspaceMode === "play" && hintMode === "next") {
      hintsUsed += 1;
      persistPlayProgress();
    }
    triggerBtn.setAttribute("aria-busy", "true");
    triggerBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const result = await requestPartial(hintUrl, {
          method: "POST",
          body: JSON.stringify({ ...store.toPayload(), hint_mode: hintMode }),
          headers: { "Content-Type": "application/json" },
        });
        if (isDisposed) {
          return;
        }
        if (result.ok) {
          swapPartial(hintResultPanel, result.html);
          if (hintMode === "next") {
            hydrateHintPanel();
          } else {
            hydrateWalkthroughPanel();
          }
        } else {
          // Error partials (e.g. validation banners) are rendered server-side.
          if (result.html.trim().length > 0) {
            swapPartial(hintResultPanel, result.html);
          }
          const message = `Hint request failed (${String(result.status)}).`;
          showToast(message, "error", root);
        }
      } catch {
        if (isDisposed) {
          return;
        }
        const message = "Network error while requesting hint.";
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

  // --- Epic 5 Play Mode, Import/Export, Share, and New Game Handlers ---

  const handleModeClick = (event: Event): void => {
    const btn = event.currentTarget;
    if (!(btn instanceof HTMLButtonElement)) {
      return;
    }
    const nextMode = btn.getAttribute("data-mode-btn");
    if (nextMode !== "solver" && nextMode !== "play") {
      return;
    }
    if (workspaceMode === nextMode) {
      return;
    }
    workspaceMode = nextMode;
    if (workspaceMode === "play") {
      startPlayTimer();
    } else {
      stopPlayTimer();
    }
    syncPlayControlsUi();
    render();
  };

  const handleTimerPauseClick = (): void => {
    if (workspaceMode !== "play" || completed) {
      return;
    }
    isTimerPaused = !isTimerPaused;
    if (isTimerPaused) {
      stopPlayTimer();
      persistPlayProgress();
    } else {
      startPlayTimer();
    }
    syncPlayControlsUi();
  };

  const handleVisibilityChange = (): void => {
    if (root.hidden && workspaceMode === "play" && !isTimerPaused && !completed) {
      isTimerPaused = true;
      stopPlayTimer();
      syncPlayControlsUi();
      persistPlayProgress();
    }
  };

  const handleMistakeModeChange = (): void => {
    if (mistakeModeSelect === null || !isMistakeModeValue(mistakeModeSelect.value)) {
      return;
    }
    mistakeMode = mistakeModeSelect.value;
    persistPlayProgress();
    render();
  };

  const handleAutoCleanChange = (): void => {
    if (autoCleanNotesCheckbox === null) {
      return;
    }
    autoCleanNotes = autoCleanNotesCheckbox.checked;
    persistPlayProgress();
  };

  const handleAutoCandidatesClick = (): void => {
    const candidates = computeAutoCandidates(store.values, store.cages, store.variant);
    const targetCorner: Set<number>[] = Array.from({ length: CELL_COUNT }, (_, idx) => {
      const cellCands = candidates.get(idx);
      return cellCands !== undefined ? new Set<number>(cellCands) : new Set<number>();
    });
    applyNotesDiffToStore(targetCorner, store.centerNotes);
    persistPlayProgress();
    showToast("Auto-candidates filled into corner notes.", "info", root);
  };

  const handleNewGameClick = (): void => {
    if (newGameBtn === null) {
      return;
    }
    const difficulty = newGameDifficultySelect?.value ?? "medium";
    const variant = store.variant;
    newGameBtn.setAttribute("aria-busy", "true");
    newGameBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const result = await postJson<InitialPuzzlePayload>(
          newGameUrl,
          { variant, difficulty },
          root,
        );
        if (isDisposed) {
          return;
        }
        if (result.ok && result.data !== null && typeof result.data.grid === "string") {
          cancelActivePoll();
          clearStepOverlays();
          workspaceMode = "play";
          loadPuzzlePayload(result.data, { restoreSaved: false });
          startPlayTimer();
          persistPlayProgress();
          showToast(`Started new ${variant} (${difficulty}) puzzle.`, "success", root);
        } else {
          showToast(`Could not load new puzzle (${String(result.status)}).`, "error", root);
        }
      } catch {
        if (!isDisposed) {
          showToast("Network error while fetching a new puzzle.", "error", root);
        }
      } finally {
        if (!isDisposed) {
          newGameBtn.removeAttribute("aria-busy");
          newGameBtn.disabled = false;
        }
      }
    })();
  };

  const handleOpenImportClick = (): void => {
    if (importErrorEl !== null) {
      importErrorEl.textContent = "";
      importErrorEl.classList.add("hidden");
    }
    importModal?.classList.remove("hidden");
    importTextarea?.focus();
  };

  const handleCloseImportClick = (): void => {
    importModal?.classList.add("hidden");
  };

  const handleImportSubmitClick = (): void => {
    if (importSubmitBtn === null) {
      return;
    }
    const raw = importTextarea?.value ?? "";
    importSubmitBtn.setAttribute("aria-busy", "true");
    importSubmitBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const result = await postJson<ImportResponseJson>(importUrl, { raw }, root);
        if (isDisposed) {
          return;
        }
        if (
          result.ok &&
          result.data !== null &&
          (result.data.variant === "classic" || result.data.variant === "killer") &&
          typeof result.data.grid === "string"
        ) {
          cancelActivePoll();
          cancelActiveOcrPoll();
          clearStepOverlays();
          loadPuzzlePayload({
            variant: result.data.variant,
            grid: result.data.grid,
            cages: result.data.cages ?? [],
            ...(result.data.modifiers !== undefined ? { modifiers: result.data.modifiers } : {}),
          });
          importModal?.classList.add("hidden");
          if (importErrorEl !== null) {
            importErrorEl.textContent = "";
            importErrorEl.classList.add("hidden");
          }
          showToast("Puzzle imported successfully.", "success", root);
        } else {
          const detail =
            result.data?.details !== undefined && result.data.details.length > 0
              ? result.data.details.join(" ")
              : result.status === 413
                ? "Import payload exceeds the 64 KiB size limit."
                : "Invalid puzzle format. Please check your input.";
          if (importErrorEl !== null) {
            importErrorEl.textContent = detail;
            importErrorEl.classList.remove("hidden");
          }
          showToast(detail, "error", root);
        }
      } catch {
        if (!isDisposed) {
          const msg = "Network error while importing puzzle.";
          if (importErrorEl !== null) {
            importErrorEl.textContent = msg;
            importErrorEl.classList.remove("hidden");
          }
          showToast(msg, "error", root);
        }
      } finally {
        if (!isDisposed) {
          importSubmitBtn.removeAttribute("aria-busy");
          importSubmitBtn.disabled = false;
        }
      }
    })();
  };

  const handleExportStringClick = (): void => {
    const gridString = store.values.join("");
    void (async (): Promise<void> => {
      const copied = await copyTextToClipboard(gridString);
      if (!isDisposed) {
        showToast(
          copied
            ? "Copied 81-character puzzle string to clipboard."
            : `Exported puzzle string: ${gridString}`,
          copied ? "success" : "info",
          root,
        );
      }
    })();
  };

  const handleExportJsonClick = (): void => {
    const jsonText = JSON.stringify(store.toPayload(), null, 2);
    void (async (): Promise<void> => {
      const copied = await copyTextToClipboard(jsonText);
      if (!isDisposed) {
        showToast(
          copied ? "Copied puzzle JSON to clipboard." : "Puzzle JSON ready for export.",
          copied ? "success" : "info",
          root,
        );
      }
    })();
  };

  const handleShareClick = (): void => {
    if (shareBtn === null) {
      return;
    }
    shareBtn.setAttribute("aria-busy", "true");
    shareBtn.disabled = true;

    void (async (): Promise<void> => {
      try {
        const result = await postJson<ShareResponseJson>(shareUrl, store.toPayload(), root);
        if (isDisposed) {
          return;
        }
        if (result.ok && result.data !== null && typeof result.data.share_url === "string") {
          const sharePath = result.data.share_url;
          const printPath = typeof result.data.print_url === "string" ? result.data.print_url : null;
          if (typeof result.data.slug === "string" && result.data.slug.length > 0) {
            activeSlug = result.data.slug;
          }
          updateShareAndPrintLinks(sharePath, printPath);

          let fullUrl = sharePath;
          try {
            const baseHref =
              typeof root.location?.href === "string" && root.location.href.length > 0
                ? root.location.href
                : "http://localhost:8000";
            fullUrl = new URL(sharePath, baseHref).toString();
          } catch {
            fullUrl = sharePath;
          }

          const copied = await copyTextToClipboard(fullUrl);
          if (!isDisposed) {
            showToast(
              copied ? "Share permalink copied to clipboard!" : `Share link ready: ${sharePath}`,
              "success",
              root,
            );
          }
        } else {
          showToast(`Could not create share link (${String(result.status)}).`, "error", root);
        }
      } catch {
        if (!isDisposed) {
          showToast("Network error while creating share link.", "error", root);
        }
      } finally {
        if (!isDisposed) {
          shareBtn.removeAttribute("aria-busy");
          shareBtn.disabled = false;
        }
      }
    })();
  };

  const handleVictoryCloseClick = (): void => {
    victoryModal?.classList.add("hidden");
  };

  // --- Epic 6 Variant Modifiers & Photo/Screenshot OCR Upload Handlers ---

  const handleModifierChange = (event: Event): void => {
    const checkbox = event.currentTarget;
    if (!(checkbox instanceof HTMLInputElement)) {
      return;
    }
    const rawMod = checkbox.getAttribute("data-modifier-toggle") ?? "";
    if (isVariantModifier(rawMod)) {
      clearStepOverlays();
      store.toggleModifier(rawMod, checkbox.checked);
    }
  };

  /**
   * Hydrates a newly swapped `#ocr-result-panel`:
   * - Polls `[data-ocr-pending][data-ocr-poll-url]` with gentle backoff until completion.
   * - Reads `#ocr-payload-data` inside `[data-ocr-result]` and hydrates `BoardStore`
   *   with editable digits and `.cell-low-confidence` highlights when `status === "succeeded"`.
   */
  const hydrateOcrResultPanel = (attempt = 0): void => {
    if (ocrResultPanel === null || isDisposed) {
      return;
    }

    const pendingEl = ocrResultPanel.querySelector<HTMLElement>("[data-ocr-pending]");
    if (pendingEl !== null) {
      announce("Scanning image in background.");
      const pollUrl = pendingEl.getAttribute("data-ocr-poll-url")?.trim() ?? "";
      if (pollUrl.length === 0 || attempt >= MAX_POLL_ATTEMPTS) {
        if (attempt >= MAX_POLL_ATTEMPTS) {
          const timeoutMsg =
            "OCR extraction is still running in the background. Please try again shortly.";
          announce(timeoutMsg);
          showToast(timeoutMsg, "info", root);
        }
        return;
      }

      const delay = POLL_BACKOFF_MS[Math.min(attempt, POLL_BACKOFF_MS.length - 1)] ?? 2000;
      ocrPollTimerId = setTimeout(() => {
        ocrPollTimerId = null;
        if (isDisposed) {
          return;
        }
        const controller = new AbortController();
        ocrPollAbortController = controller;

        void (async (): Promise<void> => {
          try {
            const html = await fetchPartial(pollUrl, {
              method: "GET",
              signal: controller.signal,
            });
            if (isDisposed) {
              return;
            }
            swapPartial(ocrResultPanel, html);
            hydrateOcrResultPanel(attempt + 1);
          } catch (error: unknown) {
            if (isDisposed || (error instanceof Error && error.name === "AbortError")) {
              return;
            }
            const errMsg = "Failed to check OCR extraction status.";
            announce(errMsg);
            showToast(errMsg, "error", root);
          } finally {
            if (ocrPollAbortController === controller) {
              ocrPollAbortController = null;
            }
          }
        })();
      }, delay);
      return;
    }

    const resultEl = ocrResultPanel.querySelector<HTMLElement>("[data-ocr-result]");
    if (resultEl === null) {
      return;
    }

    const payload = readJsonScript<OcrExtractionPayload>(ocrResultPanel, "ocr-payload-data");
    if (payload === null) {
      return;
    }

    if (
      payload.status === "succeeded" &&
      typeof payload.grid === "string" &&
      payload.grid.length === CELL_COUNT
    ) {
      const lowConf = Array.isArray(payload.low_confidence_cells)
        ? payload.low_confidence_cells
        : [];
      store.loadOcrResult(payload.grid, lowConf);
      const reviewCount = store.getLowConfidenceCells().size;
      const msg =
        reviewCount > 0
          ? `OCR extracted grid. Review ${String(reviewCount)} highlighted cell${reviewCount === 1 ? "" : "s"} before solving.`
          : "OCR extracted grid into the board.";
      announce(msg);
      showToast(msg, reviewCount > 0 ? "info" : "success", root);
    } else if (payload.status === "failed") {
      const errMsg =
        payload.error_message !== undefined && payload.error_message.length > 0
          ? payload.error_message
          : "OCR extraction failed.";
      announce(errMsg);
      showToast(errMsg, "error", root);
    }
  };

  const handleOcrUploadSubmit = (event: Event): void => {
    event.preventDefault();
    if (ocrUploadForm === null || ocrResultPanel === null) {
      return;
    }

    const selectedFile = ocrFileInput?.files?.[0] ?? null;
    if (selectedFile === null) {
      const msg = "Please select a Sudoku photo or screenshot to upload.";
      announce(msg);
      showToast(msg, "error", root);
      return;
    }

    cancelActiveOcrPoll();
    clearStepOverlays();
    if (ocrUploadBtn !== null) {
      ocrUploadBtn.setAttribute("aria-busy", "true");
      ocrUploadBtn.disabled = true;
    }

    const formData = new FormData();
    const fieldName = ocrFileInput?.getAttribute("name")?.trim();
    formData.append(
      fieldName !== undefined && fieldName.length > 0 ? fieldName : "image",
      selectedFile,
    );

    void (async (): Promise<void> => {
      try {
        const result = await requestPartial(ocrUploadUrl, {
          method: "POST",
          body: formData,
        });
        if (isDisposed) {
          return;
        }
        if (result.ok) {
          swapPartial(ocrResultPanel, result.html);
          hydrateOcrResultPanel(0);
        } else {
          // Error partials (e.g. validation banners) are rendered server-side.
          if (result.html.trim().length > 0) {
            swapPartial(ocrResultPanel, result.html);
          }
          const message = `OCR upload failed (${String(result.status)}).`;
          announce(message);
          showToast(message, "error", root);
        }
      } catch {
        if (isDisposed) {
          return;
        }
        const message = "Network error while uploading image for OCR.";
        announce(message);
        showToast(message, "error", root);
      } finally {
        if (!isDisposed && ocrUploadBtn !== null) {
          ocrUploadBtn.removeAttribute("aria-busy");
          ocrUploadBtn.disabled = false;
        }
      }
    })();
  };

  // Attach listeners
  gridEl.addEventListener("pointerdown", handleGridPointerDown);
  gridEl.addEventListener("pointermove", handleGridPointerMove);
  gridEl.addEventListener("pointerover", handleGridPointerOver);
  root.addEventListener("pointerup", handlePointerEnd);
  root.addEventListener("pointercancel", handlePointerEnd);
  root.addEventListener("visibilitychange", handleVisibilityChange);
  workspace.addEventListener("keydown", handleKeyDown);
  cageSumInput?.addEventListener("keydown", handleCageSumKeyDown);

  for (const btn of variantButtons) {
    btn.addEventListener("click", handleVariantClick);
  }
  for (const checkbox of modifierCheckboxes) {
    checkbox.addEventListener("change", handleModifierChange);
  }
  for (const btn of modeButtons) {
    btn.addEventListener("click", handleModeClick);
  }
  timerPauseBtn?.addEventListener("click", handleTimerPauseClick);
  mistakeModeSelect?.addEventListener("change", handleMistakeModeChange);
  autoCleanNotesCheckbox?.addEventListener("change", handleAutoCleanChange);
  autoCandidatesBtn?.addEventListener("click", handleAutoCandidatesClick);
  newGameBtn?.addEventListener("click", handleNewGameClick);

  openImportBtn?.addEventListener("click", handleOpenImportClick);
  closeImportBtn?.addEventListener("click", handleCloseImportClick);
  importSubmitBtn?.addEventListener("click", handleImportSubmitClick);
  ocrUploadForm?.addEventListener("submit", handleOcrUploadSubmit);
  exportStringBtn?.addEventListener("click", handleExportStringClick);
  exportJsonBtn?.addEventListener("click", handleExportJsonClick);
  shareBtn?.addEventListener("click", handleShareClick);
  victoryCloseBtn?.addEventListener("click", handleVictoryCloseClick);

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

  // Hydrate optional server-embedded initial puzzle payload & restore saved Play progress
  const initialPuzzle = readJsonScript<InitialPuzzlePayload>(root, "initial-puzzle-data");
  if (initialPuzzle !== null && typeof initialPuzzle.grid === "string") {
    loadPuzzlePayload(initialPuzzle, { restoreSaved: workspaceMode === "play" });
  } else {
    const initialCheckedModifiers: VariantModifier[] = [];
    for (const checkbox of modifierCheckboxes) {
      const rawMod = checkbox.getAttribute("data-modifier-toggle") ?? "";
      if (checkbox.checked && isVariantModifier(rawMod)) {
        initialCheckedModifiers.push(rawMod);
      }
    }
    if (initialCheckedModifiers.length > 0) {
      store.setModifiers(initialCheckedModifiers);
    }
    syncPlayControlsUi();
  }

  if (workspaceMode === "play" && !completed) {
    startPlayTimer();
  }

  render();

  return (): void => {
    isDisposed = true;
    cancelActivePoll();
    cancelActiveOcrPoll();
    stopPlayTimer();
    unsubscribeStore();
    cleanupDrawer?.();

    gridEl.removeEventListener("pointerdown", handleGridPointerDown);
    gridEl.removeEventListener("pointermove", handleGridPointerMove);
    gridEl.removeEventListener("pointerover", handleGridPointerOver);
    root.removeEventListener("pointerup", handlePointerEnd);
    root.removeEventListener("pointercancel", handlePointerEnd);
    root.removeEventListener("visibilitychange", handleVisibilityChange);
    workspace.removeEventListener("keydown", handleKeyDown);
    cageSumInput?.removeEventListener("keydown", handleCageSumKeyDown);

    for (const btn of variantButtons) {
      btn.removeEventListener("click", handleVariantClick);
    }
    for (const checkbox of modifierCheckboxes) {
      checkbox.removeEventListener("change", handleModifierChange);
    }
    for (const btn of modeButtons) {
      btn.removeEventListener("click", handleModeClick);
    }
    timerPauseBtn?.removeEventListener("click", handleTimerPauseClick);
    mistakeModeSelect?.removeEventListener("change", handleMistakeModeChange);
    autoCleanNotesCheckbox?.removeEventListener("change", handleAutoCleanChange);
    autoCandidatesBtn?.removeEventListener("click", handleAutoCandidatesClick);
    newGameBtn?.removeEventListener("click", handleNewGameClick);

    openImportBtn?.removeEventListener("click", handleOpenImportClick);
    closeImportBtn?.removeEventListener("click", handleCloseImportClick);
    importSubmitBtn?.removeEventListener("click", handleImportSubmitClick);
    ocrUploadForm?.removeEventListener("submit", handleOcrUploadSubmit);
    exportStringBtn?.removeEventListener("click", handleExportStringClick);
    exportJsonBtn?.removeEventListener("click", handleExportJsonClick);
    shareBtn?.removeEventListener("click", handleShareClick);
    victoryCloseBtn?.removeEventListener("click", handleVictoryCloseClick);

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
