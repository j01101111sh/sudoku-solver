/**
 * Vitest + Happy DOM integration tests for `workspaceController.ts`
 * (`initSudokuWorkspace` and `initCombinationCalculator`).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  initCombinationCalculator,
  initSudokuWorkspace,
  toSafeSameOriginPath,
} from "../src/sudoku/workspaceController";

/** Valid 81-character solved Classic Sudoku grid used across solver tests. */
const SAMPLE_SOLUTION_81 =
  "534678912672195348198342567859761423426853791713924856961537284287419635345286179";

/**
 * Flushes pending promise microtasks and macrotasks so async fetch handlers settle.
 *
 * @returns Promise resolving on the next timer tick.
 */
function flushAsyncWork(): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, 0);
  });
}

/**
 * Mounts a minimal but complete Django `workspace.html` DOM fixture into `document.body`.
 *
 * Mirrors all `data-*` attributes and `json_script` IDs emitted by
 * `src/templates/puzzles/workspace.html` and `src/templates/base.html`.
 */
function mountWorkspaceFixture(): void {
  const presets = [
    {
      id: "classic-easy",
      name: "Classic Easy",
      variant: "classic",
      difficulty: "easy",
      grid: `530070000${"0".repeat(72)}`,
      cages: [],
    },
    {
      id: "killer-easy",
      name: "Killer Easy",
      variant: "killer",
      difficulty: "easy",
      grid: "0".repeat(81),
      cages: [
        {
          cells: [
            [0, 0],
            [0, 1],
          ],
          target_sum: 9,
        },
      ],
    },
  ];

  const workspace = document.createElement("section");
  workspace.setAttribute("data-sudoku-workspace", "");
  workspace.setAttribute("data-solve-url", "/solve/");
  workspace.setAttribute("data-hint-url", "/hints/");
  workspace.setAttribute("data-combinations-url", "/tools/killer-combinations/");

  const presetsScript = document.createElement("script");
  presetsScript.id = "puzzle-presets-data";
  presetsScript.type = "application/json";
  presetsScript.textContent = JSON.stringify(presets);
  workspace.append(presetsScript);

  // Variant buttons
  const classicBtn = document.createElement("button");
  classicBtn.type = "button";
  classicBtn.setAttribute("data-variant-btn", "classic");
  const killerBtn = document.createElement("button");
  killerBtn.type = "button";
  killerBtn.setAttribute("data-variant-btn", "killer");
  workspace.append(classicBtn, killerBtn);

  // Preset selector
  const presetSelect = document.createElement("select");
  presetSelect.setAttribute("data-preset-select", "");
  const defaultOpt = document.createElement("option");
  defaultOpt.value = "";
  const classicOpt = document.createElement("option");
  classicOpt.value = "classic-easy";
  const killerOpt = document.createElement("option");
  killerOpt.value = "killer-easy";
  presetSelect.append(defaultOpt, classicOpt, killerOpt);
  workspace.append(presetSelect);

  // 9x9 grid container (hydrated by initSudokuWorkspace)
  const grid = document.createElement("div");
  grid.setAttribute("data-sudoku-grid", "");
  grid.setAttribute("role", "grid");
  workspace.append(grid);

  // Keypad & toolbar
  for (let d = 1; d <= 9; d += 1) {
    const key = document.createElement("button");
    key.type = "button";
    key.setAttribute("data-digit-key", String(d));
    key.textContent = String(d);
    workspace.append(key);
  }

  const clearKey = document.createElement("button");
  clearKey.type = "button";
  clearKey.setAttribute("data-clear-key", "");
  const pencilToggle = document.createElement("button");
  pencilToggle.type = "button";
  pencilToggle.setAttribute("data-pencil-toggle", "");
  const undoBtn = document.createElement("button");
  undoBtn.type = "button";
  undoBtn.setAttribute("data-undo-btn", "");
  const redoBtn = document.createElement("button");
  redoBtn.type = "button";
  redoBtn.setAttribute("data-redo-btn", "");
  workspace.append(clearKey, pencilToggle, undoBtn, redoBtn);

  // Killer controls
  const killerControls = document.createElement("section");
  killerControls.setAttribute("data-killer-controls", "");
  killerControls.classList.add("hidden");

  const cellsCount = document.createElement("strong");
  cellsCount.setAttribute("data-killer-cells-count", "");
  const sumTotal = document.createElement("strong");
  sumTotal.setAttribute("data-killer-sum-total", "");
  const cageSumInput = document.createElement("input");
  cageSumInput.type = "number";
  cageSumInput.setAttribute("data-cage-sum-input", "");
  const createCageBtn = document.createElement("button");
  createCageBtn.type = "button";
  createCageBtn.setAttribute("data-create-cage-btn", "");
  const deleteCageBtn = document.createElement("button");
  deleteCageBtn.type = "button";
  deleteCageBtn.setAttribute("data-delete-cage-btn", "");
  const autofillBtn = document.createElement("button");
  autofillBtn.type = "button";
  autofillBtn.setAttribute("data-autofill-cages-btn", "");
  const clearCagesBtn = document.createElement("button");
  clearCagesBtn.type = "button";
  clearCagesBtn.setAttribute("data-clear-cages-btn", "");
  killerControls.append(
    cellsCount,
    sumTotal,
    cageSumInput,
    createCageBtn,
    deleteCageBtn,
    autofillBtn,
    clearCagesBtn,
  );
  workspace.append(killerControls);

  // Action bar
  const solveBtn = document.createElement("button");
  solveBtn.type = "button";
  solveBtn.setAttribute("data-solve-btn", "");
  const hintBtn = document.createElement("button");
  hintBtn.type = "button";
  hintBtn.setAttribute("data-hint-btn", "");
  const walkthroughBtn = document.createElement("button");
  walkthroughBtn.type = "button";
  walkthroughBtn.setAttribute("data-walkthrough-btn", "");
  const clearBoardBtn = document.createElement("button");
  clearBoardBtn.type = "button";
  clearBoardBtn.setAttribute("data-clear-board-btn", "");
  workspace.append(solveBtn, hintBtn, walkthroughBtn, clearBoardBtn);

  // Partial targets
  const solvePanel = document.createElement("div");
  solvePanel.id = "solve-result-panel";
  const hintPanel = document.createElement("div");
  hintPanel.id = "hint-result-panel";
  workspace.append(solvePanel, hintPanel);

  // Combination calculator drawer
  const drawer = document.createElement("details");
  drawer.setAttribute("data-combination-drawer", "");
  const sizeInput = document.createElement("input");
  sizeInput.type = "number";
  sizeInput.value = "3";
  sizeInput.setAttribute("data-combo-size", "");
  const sumInput = document.createElement("input");
  sumInput.type = "number";
  sumInput.value = "15";
  sumInput.setAttribute("data-combo-sum", "");
  const syncCheckbox = document.createElement("input");
  syncCheckbox.type = "checkbox";
  syncCheckbox.setAttribute("data-combo-sync-cage", "");
  drawer.append(sizeInput, sumInput, syncCheckbox);

  for (let d = 1; d <= 9; d += 1) {
    const incBtn = document.createElement("button");
    incBtn.type = "button";
    incBtn.setAttribute("data-combo-include-digit", String(d));
    const excBtn = document.createElement("button");
    excBtn.type = "button";
    excBtn.setAttribute("data-combo-exclude-digit", String(d));
    drawer.append(incBtn, excBtn);
  }
  const comboResults = document.createElement("div");
  comboResults.setAttribute("data-combo-results", "");
  drawer.append(comboResults);
  workspace.append(drawer);

  // Toast region from base.html
  const toastRegion = document.createElement("div");
  toastRegion.id = "toast-region";

  document.body.replaceChildren(workspace, toastRegion);
}

/**
 * Verifies that no element in `document.body` has an inline `style` attribute
 * and no executable `<script>` element (other than `type="application/json"`) exists.
 */
function assertCspSafeDom(): void {
  const styled = document.body.querySelectorAll("[style]");
  expect(styled).toHaveLength(0);

  for (const script of document.body.querySelectorAll("script")) {
    expect(script.getAttribute("type")).toBe("application/json");
  }
}

describe("workspaceController integration", () => {
  let cleanup: (() => void) | null = null;

  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token; path=/";
    mountWorkspaceFixture();
  });

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it("renders 81 cells, handles keyboard navigation/entry/undo/redo, and Killer drag cage creation", () => {
    cleanup = initSudokuWorkspace(document);

    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells).toHaveLength(81);
    expect(cells[2]?.classList.contains("box-border-right")).toBe(true);
    expect(cells[18]?.classList.contains("box-border-bottom")).toBe(true);

    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    expect(workspace).not.toBeNull();

    // Enter digit 7 at cell 0, move right, enter 4, undo, redo
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "7", bubbles: true }));
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("7");

    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "4", bubbles: true }));
    expect(cells[1]?.querySelector(".cell-value")?.textContent).toBe("4");

    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "z", ctrlKey: true, bubbles: true }),
    );
    expect(cells[1]?.querySelector(".cell-value")).toBeNull();

    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "y", ctrlKey: true, bubbles: true }),
    );
    expect(cells[1]?.querySelector(".cell-value")?.textContent).toBe("4");

    // Switch to Killer mode and drag-select cells 0 and 1 to form a cage with sum 11
    document.querySelector<HTMLButtonElement>('[data-variant-btn="killer"]')?.click();
    const killerControls = document.querySelector<HTMLElement>("[data-killer-controls]");
    expect(killerControls?.classList.contains("hidden")).toBe(false);

    cells[0]?.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    cells[1]?.dispatchEvent(new PointerEvent("pointerover", { bubbles: true }));
    document.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));

    const sumInput = document.querySelector<HTMLInputElement>("[data-cage-sum-input]");
    if (sumInput !== null) {
      sumInput.value = "11";
    }
    document.querySelector<HTMLButtonElement>("[data-create-cage-btn]")?.click();

    expect(cells[0]?.querySelector("[data-cage-sum-badge]")?.textContent).toBe("11");
    expect(cells[0]?.querySelector(".cage-border-top")).not.toBeNull();
    expect(cells[0]?.querySelector(".cage-border-right")).toBeNull();
    expect(cells[1]?.querySelector(".cage-border-right")).not.toBeNull();
    expect(document.querySelector("[data-killer-cells-count]")?.textContent).toBe("2");
    expect(document.querySelector("[data-killer-sum-total]")?.textContent).toBe("11");

    assertCspSafeDom();
  });

  it("handles sync solve POST, swaps #solve-result-panel, and hydrates board without losing input on 400", async () => {
    cleanup = initSudokuWorkspace(document);

    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "5", bubbles: true }));

    // First test 400 error response: should swap alert without wiping user's digit 5
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response('<div role="alert" data-puzzle-error-banner>Invalid puzzle</div>', {
          status: 400,
          statusText: "Bad Request",
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          [
            '<article data-solve-result data-solution-status="solved_unique">',
            '  <div data-solve-payload class="hidden">',
            `    <script id="solve-payload-data" type="application/json">${JSON.stringify({
              solution_status: "solved_unique",
              solution: SAMPLE_SOLUTION_81,
              second_solution: null,
            })}</script>`,
            "  </div>",
            "</article>",
          ].join(""),
          { status: 200 },
        ),
      );

    document.querySelector<HTMLButtonElement>("[data-solve-btn]")?.click();
    await flushAsyncWork();

    expect(document.querySelector("[data-puzzle-error-banner]")?.textContent).toBe("Invalid puzzle");
    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("5");

    // Now test 200 sync solve
    document.querySelector<HTMLButtonElement>("[data-solve-btn]")?.click();
    await flushAsyncWork();

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(cells[2]?.querySelector(".cell-value")?.textContent).toBe("4");
    expect(cells[2]?.classList.contains("cell-solved")).toBe(true);
    expect(cells[80]?.querySelector(".cell-value")?.textContent).toBe("9");

    assertCspSafeDom();
  });

  it("polls async 202 #job_pending until #solve-result arrives and hydrates the board", async () => {
    vi.useFakeTimers();
    cleanup = initSudokuWorkspace(document);

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          '<article data-job-pending data-poll-url="/jobs/tok-123/status/" data-job-status="queued"></article>',
          { status: 202 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          [
            '<article data-solve-result data-solution-status="solved_unique">',
            '  <div data-solve-payload class="hidden">',
            `    <script id="solve-payload-data" type="application/json">${JSON.stringify({
              solution_status: "solved_unique",
              solution: SAMPLE_SOLUTION_81,
            })}</script>`,
            "  </div>",
            "</article>",
          ].join(""),
          { status: 200 },
        ),
      );

    document.querySelector<HTMLButtonElement>("[data-solve-btn]")?.click();
    await vi.advanceTimersByTimeAsync(10);

    expect(document.querySelector("[data-job-pending]")).not.toBeNull();
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Advance past 500ms first backoff delay
    await vi.advanceTimersByTimeAsync(550);

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(document.querySelector("[data-solve-result]")).not.toBeNull();
    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("5");
    expect(cells[80]?.querySelector(".cell-value")?.textContent).toBe("9");

    assertCspSafeDom();
  });

  it("applies 3-level progressive hints and scrubs walkthrough steps forward and backward", async () => {
    cleanup = initSudokuWorkspace(document);

    const hintStep = {
      technique: "naked_single",
      difficulty_weight: 1,
      placements: [{ row: 0, col: 2, digit: 4 }],
      eliminations: [],
      highlight_cells: [[0, 0]],
      highlight_cages: [],
      explanation: "R1C3 must be 4.",
    };

    const walkthroughSteps = [
      hintStep,
      {
        technique: "hidden_single",
        difficulty_weight: 2,
        placements: [{ row: 0, col: 3, digit: 6 }],
        eliminations: [],
        highlight_cells: [[0, 2]],
        highlight_cages: [],
        explanation: "R1C4 must be 6.",
      },
    ];

    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          [
            "<article data-hint-panel>",
            '  <div data-hint-level="1">Nudge</div>',
            '  <details data-hint-level="2"><summary>Explain</summary><p>R1C3 must be 4.</p></details>',
            '  <button type="button" data-apply-hint-btn>Apply Hint</button>',
            `  <script id="hint-step-data" type="application/json">${JSON.stringify(hintStep)}</script>`,
            "</article>",
          ].join(""),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          [
            '<article data-walkthrough-panel data-step-count="2">',
            '  <button type="button" data-walkthrough-prev>Previous</button>',
            '  <button type="button" data-walkthrough-next>Next Step</button>',
            '  <span data-walkthrough-counter>Step 0 / 2</span>',
            '  <p data-walkthrough-explanation>Start</p>',
            `  <script id="walkthrough-steps-data" type="application/json">${JSON.stringify(walkthroughSteps)}</script>`,
            "</article>",
          ].join(""),
          { status: 200 },
        ),
      );

    // Request next hint and verify highlight + Apply Hint
    document.querySelector<HTMLButtonElement>("[data-hint-btn]")?.click();
    await flushAsyncWork();

    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells[0]?.classList.contains("cell-step-cause")).toBe(true);
    expect(cells[2]?.classList.contains("cell-step-target")).toBe(true);

    document.querySelector<HTMLButtonElement>("[data-apply-hint-btn]")?.click();
    expect(cells[2]?.querySelector(".cell-value")?.textContent).toBe("4");

    // Request walkthrough and scrub Next -> Next -> Previous
    document.querySelector<HTMLButtonElement>("[data-walkthrough-btn]")?.click();
    await flushAsyncWork();

    const nextBtn = document.querySelector<HTMLButtonElement>("[data-walkthrough-next]");
    const prevBtn = document.querySelector<HTMLButtonElement>("[data-walkthrough-prev]");
    const counter = document.querySelector<HTMLElement>("[data-walkthrough-counter]");
    const explanation = document.querySelector<HTMLElement>("[data-walkthrough-explanation]");

    nextBtn?.click();
    expect(counter?.textContent).toBe("Step 1 / 2");
    expect(explanation?.textContent).toBe("R1C3 must be 4.");

    nextBtn?.click();
    expect(counter?.textContent).toBe("Step 2 / 2");
    expect(explanation?.textContent).toBe("R1C4 must be 6.");
    expect(cells[3]?.querySelector(".cell-value")?.textContent).toBe("6");

    prevBtn?.click();
    expect(counter?.textContent).toBe("Step 1 / 2");
    expect(cells[3]?.querySelector(".cell-value")).toBeNull();

    assertCspSafeDom();
  });

  it("filters Killer combinations live, toggles scratchpad strike-through, and auto-syncs with selected cage", () => {
    cleanup = initSudokuWorkspace(document);

    // Exclude digit 9 for default size=3, sum=15 -> 6 exact combinations
    document.querySelector<HTMLButtonElement>('[data-combo-exclude-digit="9"]')?.click();
    const items = document.querySelectorAll<HTMLButtonElement>("[data-combo-item]");
    expect(items).toHaveLength(6);

    // Click first combination chip to strike it through
    const firstChip = items[0];
    expect(firstChip).toBeDefined();
    firstChip?.click();
    expect(firstChip?.classList.contains("combo-struck")).toBe(true);
    expect(firstChip?.getAttribute("aria-pressed")).toBe("true");

    // Load killer-easy preset (cage [0,0],[0,1] sum=9) and enable sync checkbox
    const presetSelect = document.querySelector<HTMLSelectElement>("[data-preset-select]");
    if (presetSelect !== null) {
      presetSelect.value = "killer-easy";
      presetSelect.dispatchEvent(new Event("change", { bubbles: true }));
    }

    const syncCheckbox = document.querySelector<HTMLInputElement>("[data-combo-sync-cage]");
    if (syncCheckbox !== null) {
      syncCheckbox.checked = true;
      syncCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
    }

    expect(document.querySelector<HTMLInputElement>("[data-combo-size]")?.value).toBe("2");
    expect(document.querySelector<HTMLInputElement>("[data-combo-sum]")?.value).toBe("9");

    // Standalone combination calculator check
    const standalone = document.createElement("section");
    standalone.setAttribute("data-combination-calculator", "");
    const sSize = document.createElement("input");
    sSize.setAttribute("data-combo-size", "");
    sSize.value = "2";
    const sSum = document.createElement("input");
    sSum.setAttribute("data-combo-sum", "");
    sSum.value = "3";
    const sResults = document.createElement("div");
    sResults.setAttribute("data-combo-results", "");
    standalone.append(sSize, sSum, sResults);
    document.body.append(standalone);

    const cleanupStandalone = initCombinationCalculator(document);
    expect(sResults.querySelectorAll("[data-combo-item]")).toHaveLength(1);
    expect(sResults.querySelector("[data-combo-item]")?.textContent).toBe("1 + 2");
    cleanupStandalone();

    assertCspSafeDom();
  });
});

/**
 * Mounts Epic 5 Play Mode, Import/Export/Share, and Victory modal DOM controls
 * onto the existing `[data-sudoku-workspace]` fixture.
 *
 * @param options - Optional initial mode (`"solver" | "play"`) and embedded `#initial-puzzle-data` payload.
 */
function mountEpic5WorkspaceControls(options?: {
  readonly initialMode?: "solver" | "play";
  readonly initialPuzzle?: Record<string, unknown>;
}): void {
  const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
  if (workspace === null) {
    return;
  }

  workspace.setAttribute("data-initial-mode", options?.initialMode ?? "play");
  workspace.setAttribute("data-import-url", "/import/");
  workspace.setAttribute("data-export-url", "/export/");
  workspace.setAttribute("data-share-url", "/share/");
  workspace.setAttribute("data-new-game-url", "/play/new/");
  workspace.setAttribute("data-daily-submit-url", "/daily/submit/");

  if (options?.initialPuzzle !== undefined) {
    const initScript = document.createElement("script");
    initScript.id = "initial-puzzle-data";
    initScript.type = "application/json";
    initScript.textContent = JSON.stringify(options.initialPuzzle);
    workspace.append(initScript);
  }

  // Mode switcher buttons
  const solverModeBtn = document.createElement("button");
  solverModeBtn.type = "button";
  solverModeBtn.setAttribute("data-mode-btn", "solver");
  const playModeBtn = document.createElement("button");
  playModeBtn.type = "button";
  playModeBtn.setAttribute("data-mode-btn", "play");
  workspace.append(solverModeBtn, playModeBtn);

  // Play Mode controls
  const playControls = document.createElement("section");
  playControls.setAttribute("data-play-controls", "");
  const timerEl = document.createElement("span");
  timerEl.setAttribute("data-play-timer", "");
  timerEl.textContent = "00:00";
  const pauseBtn = document.createElement("button");
  pauseBtn.type = "button";
  pauseBtn.setAttribute("data-timer-pause-btn", "");
  pauseBtn.textContent = "Pause";

  const mistakeSelect = document.createElement("select");
  mistakeSelect.setAttribute("data-mistake-mode-select", "");
  for (const mode of ["off", "conflicts", "solution"]) {
    const opt = document.createElement("option");
    opt.value = mode;
    opt.textContent = mode;
    mistakeSelect.append(opt);
  }
  mistakeSelect.value = "conflicts";

  const autoCleanCheckbox = document.createElement("input");
  autoCleanCheckbox.type = "checkbox";
  autoCleanCheckbox.checked = true;
  autoCleanCheckbox.setAttribute("data-auto-clean-notes", "");

  const autoCandidatesBtn = document.createElement("button");
  autoCandidatesBtn.type = "button";
  autoCandidatesBtn.setAttribute("data-auto-candidates-btn", "");

  const difficultySelect = document.createElement("select");
  difficultySelect.setAttribute("data-new-game-difficulty", "");
  for (const diff of ["easy", "medium", "hard", "expert"]) {
    const opt = document.createElement("option");
    opt.value = diff;
    opt.textContent = diff;
    difficultySelect.append(opt);
  }
  difficultySelect.value = "hard";

  const newGameBtn = document.createElement("button");
  newGameBtn.type = "button";
  newGameBtn.setAttribute("data-new-game-btn", "");

  playControls.append(
    timerEl,
    pauseBtn,
    mistakeSelect,
    autoCleanCheckbox,
    autoCandidatesBtn,
    difficultySelect,
    newGameBtn,
  );
  workspace.append(playControls);

  // Import / Export / Share / Print toolbar
  const openImportBtn = document.createElement("button");
  openImportBtn.type = "button";
  openImportBtn.setAttribute("data-open-import-btn", "");
  const exportStringBtn = document.createElement("button");
  exportStringBtn.type = "button";
  exportStringBtn.setAttribute("data-export-string-btn", "");
  const exportJsonBtn = document.createElement("button");
  exportJsonBtn.type = "button";
  exportJsonBtn.setAttribute("data-export-json-btn", "");
  const shareBtn = document.createElement("button");
  shareBtn.type = "button";
  shareBtn.setAttribute("data-share-btn", "");
  const shareOutput = document.createElement("input");
  shareOutput.type = "text";
  shareOutput.setAttribute("data-share-output", "");
  const printLink = document.createElement("a");
  printLink.setAttribute("data-print-link", "");
  printLink.href = "#";
  workspace.append(openImportBtn, exportStringBtn, exportJsonBtn, shareBtn, shareOutput, printLink);

  // Import modal
  const importModal = document.createElement("div");
  importModal.setAttribute("data-import-modal", "");
  importModal.classList.add("hidden");
  const importTextarea = document.createElement("textarea");
  importTextarea.setAttribute("data-import-textarea", "");
  const importSubmitBtn = document.createElement("button");
  importSubmitBtn.type = "button";
  importSubmitBtn.setAttribute("data-import-submit-btn", "");
  const importError = document.createElement("p");
  importError.setAttribute("data-import-error", "");
  importError.classList.add("hidden");
  const closeImportBtn = document.createElement("button");
  closeImportBtn.type = "button";
  closeImportBtn.setAttribute("data-close-import-btn", "");
  importModal.append(importTextarea, importSubmitBtn, importError, closeImportBtn);
  workspace.append(importModal);

  // Victory modal
  const victoryModal = document.createElement("div");
  victoryModal.setAttribute("data-victory-modal", "");
  victoryModal.classList.add("hidden");
  const victoryTime = document.createElement("span");
  victoryTime.setAttribute("data-victory-time", "");
  const victoryHints = document.createElement("span");
  victoryHints.setAttribute("data-victory-hints", "");
  const victoryMistakes = document.createElement("span");
  victoryMistakes.setAttribute("data-victory-mistakes", "");
  const victoryClose = document.createElement("button");
  victoryClose.type = "button";
  victoryClose.setAttribute("data-victory-close", "");
  victoryModal.append(victoryTime, victoryHints, victoryMistakes, victoryClose);
  workspace.append(victoryModal);
}

describe("workspaceController Epic 5 Play Mode, Import/Export, and Share", () => {
  let cleanup: (() => void) | null = null;

  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token; path=/";
    localStorage.clear();
    mountWorkspaceFixture();
  });

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    localStorage.clear();
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it("ticks Play Mode timer, pauses on button & visibilitychange, and restores saved progress from localStorage", async () => {
    vi.useFakeTimers();

    const oneMissingGrid = `0${SAMPLE_SOLUTION_81.slice(1)}`;
    mountEpic5WorkspaceControls({
      initialMode: "play",
      initialPuzzle: {
        slug: "play-restore-slug",
        variant: "classic",
        difficulty: "easy",
        grid: oneMissingGrid,
        cages: [],
        solution: SAMPLE_SOLUTION_81,
      },
    });

    cleanup = initSudokuWorkspace(document);

    const timerEl = document.querySelector<HTMLElement>("[data-play-timer]");
    const pauseBtn = document.querySelector<HTMLButtonElement>("[data-timer-pause-btn]");
    expect(timerEl?.textContent).toBe("00:00");

    await vi.advanceTimersByTimeAsync(3000);
    expect(timerEl?.textContent).toBe("00:03");

    // Pause via button
    pauseBtn?.click();
    expect(pauseBtn?.textContent).toBe("Resume");
    await vi.advanceTimersByTimeAsync(3000);
    expect(timerEl?.textContent).toBe("00:03");

    // Resume and tick 2 more seconds
    pauseBtn?.click();
    expect(pauseBtn?.textContent).toBe("Pause");
    await vi.advanceTimersByTimeAsync(2000);
    expect(timerEl?.textContent).toBe("00:05");

    // Auto-pause on document visibilitychange (hidden = true)
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(pauseBtn?.textContent).toBe("Resume");
    await vi.advanceTimersByTimeAsync(2000);
    expect(timerEl?.textContent).toBe("00:05");
    Object.defineProperty(document, "hidden", { value: false, configurable: true });

    // Re-initialize workspace and verify elapsed time was restored from localStorage
    cleanup();
    cleanup = initSudokuWorkspace(document);
    expect(document.querySelector<HTMLElement>("[data-play-timer]")?.textContent).toBe("00:05");

    assertCspSafeDom();
  });

  it("fills auto-candidates, auto-cleans peer pencil marks, highlights mistakes, and triggers Victory + Daily submit", async () => {
    // Clear (0,0)=5, (0,1)=3, (3,1)=5 (idx 28), and (8,0)=3 (idx 72) so cells 0 and 1 both genuinely have candidates {3, 5}.
    const gridChars = Array.from(SAMPLE_SOLUTION_81);
    gridChars[0] = "0";
    gridChars[1] = "0";
    gridChars[28] = "0";
    gridChars[72] = "0";
    const fourMissingGrid = gridChars.join("");

    mountEpic5WorkspaceControls({
      initialMode: "play",
      initialPuzzle: {
        slug: "daily-2026-12-11-classic",
        variant: "classic",
        difficulty: "medium",
        grid: fourMissingGrid,
        cages: [],
        solution: SAMPLE_SOLUTION_81,
        daily_challenge_id: 42,
      },
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ verified: true, current_streak: 4, longest_streak: 7 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    cleanup = initSudokuWorkspace(document);

    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    const mistakeSelect = document.querySelector<HTMLSelectElement>("[data-mistake-mode-select]");
    if (mistakeSelect !== null) {
      mistakeSelect.value = "solution";
      mistakeSelect.dispatchEvent(new Event("change", { bubbles: true }));
    }

    // Populate auto-candidates into corner notes for cells 0 and 1 (both should have {3, 5})
    document.querySelector<HTMLButtonElement>("[data-auto-candidates-btn]")?.click();
    expect(cells[0]?.querySelector(".pencil-corner")?.textContent).toContain("3");
    expect(cells[0]?.querySelector(".pencil-corner")?.textContent).toContain("5");
    expect(cells[1]?.querySelector(".pencil-corner")?.textContent).toContain("3");
    expect(cells[1]?.querySelector(".pencil-corner")?.textContent).toContain("5");

    // Enter wrong digit 3 at cell 0 (solution is 5) -> mistake highlight + auto-clean removes 3 from peer cell 1
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "3", bubbles: true }));
    expect(cells[0]?.classList.contains("cell-mistake")).toBe(true);
    expect(cells[1]?.querySelector(".pencil-corner")?.textContent).not.toContain("3");
    expect(cells[1]?.querySelector(".pencil-corner")?.textContent).toContain("5");

    // Fix cell 0 to 5 -> clears mistake highlight
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "5", bubbles: true }));
    expect(cells[0]?.classList.contains("cell-mistake")).toBe(false);

    // Fill remaining 3 cells (idx 1 -> 3, idx 28 -> 5, idx 72 -> 3) -> Victory modal revealed + POST /daily/submit/
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "3", bubbles: true }));

    cells[28]?.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    document.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "5", bubbles: true }));

    cells[72]?.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    document.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "3", bubbles: true }));
    await flushAsyncWork();

    const victoryModal = document.querySelector<HTMLElement>("[data-victory-modal]");
    expect(victoryModal?.classList.contains("hidden")).toBe(false);
    expect(document.querySelector("[data-victory-mistakes]")?.textContent).toBe("1");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy.mock.calls[0]?.[0]).toBe("/daily/submit/");

    // Close victory modal
    document.querySelector<HTMLButtonElement>("[data-victory-close]")?.click();
    expect(victoryModal?.classList.contains("hidden")).toBe(true);

    assertCspSafeDom();
  });

  it("handles Import modal success & error, Export clipboard copy, Share permalink + Print link, and New Game fetch", async () => {
    mountEpic5WorkspaceControls({ initialMode: "solver" });

    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });

    const importedGrid = `530070000${"0".repeat(72)}`;
    const newGameGrid = `034678912${SAMPLE_SOLUTION_81.slice(9)}`;

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      // 1. Import error (400)
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ error: "invalid_import", details: ["Grid must have 81 cells."] }), {
          status: 400,
          headers: { "Content-Type": "application/json" },
        }),
      )
      // 2. Import success (200)
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ variant: "classic", grid: importedGrid, cages: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      // 3. Share success (200)
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            slug: "abc123xyz",
            share_url: "/p/abc123xyz/",
            print_url: "/p/abc123xyz/print/",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      // 4. New Game success (200)
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            slug: "pool-hard-99",
            variant: "classic",
            difficulty: "hard",
            grid: newGameGrid,
            cages: [],
            solution: SAMPLE_SOLUTION_81,
            share_url: "/p/pool-hard-99/",
            print_url: "/p/pool-hard-99/print/",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );

    cleanup = initSudokuWorkspace(document);

    // Open import modal and submit invalid payload
    document.querySelector<HTMLButtonElement>("[data-open-import-btn]")?.click();
    const importModal = document.querySelector<HTMLElement>("[data-import-modal]");
    expect(importModal?.classList.contains("hidden")).toBe(false);

    const textarea = document.querySelector<HTMLTextAreaElement>("[data-import-textarea]");
    if (textarea !== null) {
      textarea.value = "too-short";
    }
    document.querySelector<HTMLButtonElement>("[data-import-submit-btn]")?.click();
    await flushAsyncWork();

    const importError = document.querySelector<HTMLElement>("[data-import-error]");
    expect(importError?.classList.contains("hidden")).toBe(false);
    expect(importError?.textContent).toContain("81 cells");

    // Submit valid import payload
    if (textarea !== null) {
      textarea.value = importedGrid;
    }
    document.querySelector<HTMLButtonElement>("[data-import-submit-btn]")?.click();
    await flushAsyncWork();

    expect(importModal?.classList.contains("hidden")).toBe(true);
    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("5");

    // Export string & JSON
    document.querySelector<HTMLButtonElement>("[data-export-string-btn]")?.click();
    await flushAsyncWork();
    expect(writeTextMock).toHaveBeenCalledWith(importedGrid);

    document.querySelector<HTMLButtonElement>("[data-export-json-btn]")?.click();
    await flushAsyncWork();
    expect(writeTextMock).toHaveBeenCalledTimes(2);

    // Share permalink updates [data-share-output] and [data-print-link]
    document.querySelector<HTMLButtonElement>("[data-share-btn]")?.click();
    await flushAsyncWork();

    const shareOutput = document.querySelector<HTMLInputElement>("[data-share-output]");
    const printLink = document.querySelector<HTMLAnchorElement>("[data-print-link]");
    expect(shareOutput?.value).toBe("/p/abc123xyz/");
    expect(printLink?.getAttribute("href")).toBe("/p/abc123xyz/print/");

    // New Game loads returned puzzle and switches into Play Mode
    document.querySelector<HTMLButtonElement>("[data-new-game-btn]")?.click();
    await flushAsyncWork();

    expect(fetchSpy).toHaveBeenCalledTimes(4);
    expect(cells[0]?.querySelector(".cell-value")).toBeNull();
    expect(cells[1]?.querySelector(".cell-value")?.textContent).toBe("3");
    expect(document.querySelector<HTMLElement>("[data-play-controls]")?.classList.contains("hidden")).toBe(false);

    assertCspSafeDom();
  });
});

/**
 * Mounts Epic 6 variant modifier checkboxes and Photo/Screenshot OCR upload controls
 * onto the existing `[data-sudoku-workspace]` fixture.
 *
 * @param options - Optional embedded `#initial-puzzle-data` payload.
 */
function mountEpic6WorkspaceControls(options?: {
  readonly initialPuzzle?: Record<string, unknown>;
}): void {
  const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
  if (workspace === null) {
    return;
  }

  workspace.setAttribute("data-ocr-upload-url", "/import/ocr/");

  if (options?.initialPuzzle !== undefined) {
    const initScript = document.createElement("script");
    initScript.id = "initial-puzzle-data";
    initScript.type = "application/json";
    initScript.textContent = JSON.stringify(options.initialPuzzle);
    workspace.append(initScript);
  }

  for (const mod of ["diagonal", "anti_knight", "anti_king"] as const) {
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.setAttribute("data-modifier-toggle", mod);
    workspace.append(checkbox);
  }

  const ocrForm = document.createElement("form");
  ocrForm.setAttribute("data-ocr-upload-form", "");
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.name = "image";
  fileInput.setAttribute("data-ocr-file-input", "");
  const uploadBtn = document.createElement("button");
  uploadBtn.type = "submit";
  uploadBtn.setAttribute("data-ocr-upload-btn", "");
  uploadBtn.textContent = "Scan Photo";
  ocrForm.append(fileInput, uploadBtn);

  const ocrPanel = document.createElement("div");
  ocrPanel.id = "ocr-result-panel";

  workspace.append(ocrForm, ocrPanel);
}

describe("workspaceController Epic 6 Variant Modifiers and OCR Upload", () => {
  let cleanup: (() => void) | null = null;

  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token; path=/";
    mountWorkspaceFixture();
  });

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it("toggles Diagonal/Anti-Knight/Anti-King checkboxes, renders .cell-diagonal, syncs initial modifiers, and sends modifiers on solve", async () => {
    mountEpic6WorkspaceControls({
      initialPuzzle: {
        slug: "diag-init",
        variant: "classic",
        difficulty: "medium",
        grid: "0".repeat(81),
        cages: [],
        modifiers: ["diagonal"],
      },
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        [
          '<article data-solve-result data-solution-status="solved_unique">',
          '  <div data-solve-payload class="hidden">',
          `    <script id="solve-payload-data" type="application/json">${JSON.stringify({
            solution_status: "solved_unique",
            solution: SAMPLE_SOLUTION_81,
          })}</script>`,
          "  </div>",
          "</article>",
        ].join(""),
        { status: 200 },
      ),
    );

    cleanup = initSudokuWorkspace(document);

    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    const diagCheckbox = document.querySelector<HTMLInputElement>('[data-modifier-toggle="diagonal"]');
    const knightCheckbox = document.querySelector<HTMLInputElement>(
      '[data-modifier-toggle="anti_knight"]',
    );

    // Synced from #initial-puzzle-data -> diagonal checked and 17 diagonal cells shaded
    expect(diagCheckbox?.checked).toBe(true);
    expect(knightCheckbox?.checked).toBe(false);
    expect(cells[0]?.classList.contains("cell-diagonal")).toBe(true);
    expect(cells[8]?.classList.contains("cell-diagonal")).toBe(true);
    expect(cells[40]?.classList.contains("cell-diagonal")).toBe(true);
    expect(cells[80]?.classList.contains("cell-diagonal")).toBe(true);
    expect(cells[1]?.classList.contains("cell-diagonal")).toBe(false);
    expect(document.querySelectorAll(".cell-diagonal")).toHaveLength(17);

    // Enable anti_knight via checkbox
    if (knightCheckbox !== null) {
      knightCheckbox.checked = true;
      knightCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
    }

    // Trigger solve and confirm sorted modifiers array is sent in JSON body
    document.querySelector<HTMLButtonElement>("[data-solve-btn]")?.click();
    await flushAsyncWork();

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const requestInit = fetchSpy.mock.calls[0]?.[1];
    const sentBody =
      typeof requestInit?.body === "string"
        ? (JSON.parse(requestInit.body) as Record<string, unknown>)
        : null;
    expect(sentBody?.modifiers).toEqual(["anti_knight", "diagonal"]);

    // Unchecking diagonal removes .cell-diagonal from all cells
    if (diagCheckbox !== null) {
      diagCheckbox.checked = false;
      diagCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
    }
    expect(document.querySelectorAll(".cell-diagonal")).toHaveLength(0);

    assertCspSafeDom();
  });

  it("uploads OCR image FormData -> polls 202 #ocr_pending -> hydrates #ocr-payload-data with .cell-low-confidence cleared on edit", async () => {
    vi.useFakeTimers();
    mountEpic6WorkspaceControls();
    cleanup = initSudokuWorkspace(document);

    const extractedGrid = `530070000${"0".repeat(72)}`;
    const confidences = Array.from({ length: 81 }, (_, idx) => (idx === 0 || idx === 4 ? 0.62 : 0.99));

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          '<article id="ocr_pending" data-ocr-pending data-ocr-poll-url="/import/ocr/tok-ocr-1/status/" data-ocr-job-token="tok-ocr-1"></article>',
          { status: 202 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          [
            '<article id="ocr_result" data-ocr-result>',
            `  <script id="ocr-payload-data" type="application/json">${JSON.stringify({
              grid: extractedGrid,
              confidences,
              low_confidence_cells: [0, 4],
              status: "succeeded",
            })}</script>`,
            "</article>",
          ].join(""),
          { status: 200 },
        ),
      );

    // Attach a mock PNG file to the file input and submit the OCR upload form
    const fileInput = document.querySelector<HTMLInputElement>("[data-ocr-file-input]");
    const mockFile = new File(["fake-png-bytes"], "board.png", { type: "image/png" });
    if (fileInput !== null) {
      Object.defineProperty(fileInput, "files", {
        value: [mockFile],
        configurable: true,
      });
    }

    const ocrForm = document.querySelector<HTMLFormElement>("[data-ocr-upload-form]");
    ocrForm?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.advanceTimersByTimeAsync(10);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy.mock.calls[0]?.[0]).toBe("/import/ocr/");
    expect(fetchSpy.mock.calls[0]?.[1]?.body).toBeInstanceOf(FormData);
    expect(document.querySelector("[data-ocr-pending]")).not.toBeNull();

    // Advance past 500ms first backoff delay -> poll completes and hydrates grid
    await vi.advanceTimersByTimeAsync(550);

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(fetchSpy.mock.calls[1]?.[0]).toBe("/import/ocr/tok-ocr-1/status/");
    expect(document.querySelector("[data-ocr-result]")).not.toBeNull();

    const cells = document.querySelectorAll<HTMLButtonElement>("[data-cell-index]");
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("5");
    expect(cells[0]?.classList.contains("cell-user")).toBe(true);
    expect(cells[0]?.classList.contains("cell-low-confidence")).toBe(true);
    expect(cells[4]?.classList.contains("cell-low-confidence")).toBe(true);
    expect(cells[1]?.classList.contains("cell-low-confidence")).toBe(false);

    // User edits flagged cell 0 to fix OCR misread -> amber .cell-low-confidence clears
    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "6", bubbles: true }));
    expect(cells[0]?.querySelector(".cell-value")?.textContent).toBe("6");
    expect(cells[0]?.classList.contains("cell-low-confidence")).toBe(false);
    expect(cells[4]?.classList.contains("cell-low-confidence")).toBe(true);

    assertCspSafeDom();
  });
});



describe("toSafeSameOriginPath", () => {
  const origin = "https://sudoku.example";

  it("keeps same-origin root-relative and absolute paths", () => {
    /** Verifies legitimate server-generated paths pass through unchanged. */
    expect(toSafeSameOriginPath("/p/abc123xyz/print/", origin)).toBe("/p/abc123xyz/print/");
    expect(toSafeSameOriginPath(`${origin}/p/abc/print/`, origin)).toBe("/p/abc/print/");
  });

  it("rejects script, data, protocol-relative, and cross-origin URLs", () => {
    /** Verifies dangerous schemes and foreign origins never produce an href. */
    expect(toSafeSameOriginPath("javascript:alert(1)", origin)).toBeNull();
    expect(toSafeSameOriginPath("JaVaScRiPt:alert(1)", origin)).toBeNull();
    expect(toSafeSameOriginPath("data:text/html,<script>alert(1)</script>", origin)).toBeNull();
    expect(toSafeSameOriginPath("//evil.example/print/", origin)).toBeNull();
    expect(toSafeSameOriginPath("https://evil.example/print/", origin)).toBeNull();
    expect(toSafeSameOriginPath("/.//evil.example/print/", origin)).toBeNull();
  });

  it("drops query strings and fragments and re-encodes path segments", () => {
    /** Verifies only an encoded pathname survives normalization. */
    expect(toSafeSameOriginPath("/p/abc/print/?x=1#frag", origin)).toBe("/p/abc/print/");
    expect(toSafeSameOriginPath('/p/a"b<c>/print/', origin)).toBe("/p/a%22b%3Cc%3E/print/");
  });
});

describe("workspaceController print link hardening", () => {
  let cleanup: (() => void) | null = null;

  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token; path=/";
    localStorage.clear();
    mountWorkspaceFixture();
  });

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    localStorage.clear();
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it("does not assign a javascript: print_url from embedded JSON to the print link", () => {
    /** Verifies DOM-embedded payload text cannot inject a script URL into href. */
    mountEpic5WorkspaceControls({
      initialMode: "solver",
      initialPuzzle: {
        slug: "evil",
        variant: "classic",
        difficulty: "easy",
        grid: "0".repeat(81),
        cages: [],
        print_url: "javascript:alert(1)",
      },
    });
    const printLink = document.querySelector<HTMLAnchorElement>("[data-print-link]");
    printLink?.classList.add("hidden");

    cleanup = initSudokuWorkspace(document);

    expect(printLink?.getAttribute("href")).toBe("#");
    expect(printLink?.classList.contains("hidden")).toBe(true);
  });

  it("assigns a same-origin print_url from embedded JSON to the print link", () => {
    /** Verifies legitimate embedded print paths are still applied and revealed. */
    mountEpic5WorkspaceControls({
      initialMode: "solver",
      initialPuzzle: {
        slug: "good",
        variant: "classic",
        difficulty: "easy",
        grid: "0".repeat(81),
        cages: [],
        print_url: "/p/good/print/",
      },
    });
    const printLink = document.querySelector<HTMLAnchorElement>("[data-print-link]");
    printLink?.classList.add("hidden");

    cleanup = initSudokuWorkspace(document);

    expect(printLink?.getAttribute("href")).toBe("/p/good/print/");
    expect(printLink?.classList.contains("hidden")).toBe(false);
  });
});
