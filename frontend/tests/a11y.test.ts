/**
 * Vitest + Happy DOM WCAG 2.2 AA accessibility, ARIA grid, live region,
 * keyboard-only Killer cage workflow, and CSS contrast/reduced-motion tests.
 */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  buildCellAriaLabel,
  initSudokuWorkspace,
} from "../src/sudoku/workspaceController";

/**
 * Flushes pending promise microtasks and macrotasks so async fetch handlers settle.
 *
 * @returns Promise resolving on the next timer tick.
 */
function flushAsyncWork(): Promise<void> {
  return new Promise((resolveTimer) => {
    setTimeout(resolveTimer, 0);
  });
}

/**
 * Computes WCAG 2.2 relative luminance for an sRGB `[r, g, b]` triple (`0..255`).
 */
function relativeLuminance(rgb: readonly [number, number, number]): number {
  const [r, g, b] = rgb.map((channel) => {
    const s = channel / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * (r ?? 0) + 0.7152 * (g ?? 0) + 0.0722 * (b ?? 0);
}

/**
 * Computes WCAG 2.2 contrast ratio between two sRGB colors.
 */
function contrastRatio(
  c1: readonly [number, number, number],
  c2: readonly [number, number, number],
): number {
  const l1 = relativeLuminance(c1);
  const l2 = relativeLuminance(c2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

/**
 * Alpha-blends a translucent sRGB foreground color over an opaque sRGB background.
 */
function alphaBlend(
  fg: readonly [number, number, number],
  bg: readonly [number, number, number],
  alpha: number,
): readonly [number, number, number] {
  return [
    Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
    Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
    Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
  ];
}

/**
 * Mounts a workspace fixture matching `src/templates/puzzles/workspace.html`
 * including ARIA live regions and Killer cage controls.
 */
function mountA11yWorkspaceFixture(): void {
  const workspace = document.createElement("section");
  workspace.setAttribute("data-sudoku-workspace", "");
  workspace.setAttribute("data-solve-url", "/solve/");
  workspace.setAttribute("data-hint-url", "/hints/");
  workspace.setAttribute("data-ocr-upload-url", "/import/ocr/");

  const liveRegion = document.createElement("div");
  liveRegion.id = "workspace-live-region";
  liveRegion.setAttribute("data-a11y-status", "");
  liveRegion.setAttribute("role", "status");
  liveRegion.setAttribute("aria-live", "polite");
  liveRegion.setAttribute("aria-atomic", "true");
  liveRegion.classList.add("sr-only");
  workspace.append(liveRegion);

  // Variant toggle buttons
  const classicBtn = document.createElement("button");
  classicBtn.type = "button";
  classicBtn.setAttribute("data-variant-btn", "classic");
  const killerBtn = document.createElement("button");
  killerBtn.type = "button";
  killerBtn.setAttribute("data-variant-btn", "killer");
  workspace.append(classicBtn, killerBtn);

  // 9x9 grid container
  const grid = document.createElement("div");
  grid.setAttribute("data-sudoku-grid", "");
  grid.setAttribute("role", "grid");
  grid.setAttribute("aria-label", "9 by 9 Sudoku board");
  workspace.append(grid);

  // Pencil toggle
  const pencilToggle = document.createElement("button");
  pencilToggle.type = "button";
  pencilToggle.setAttribute("data-pencil-toggle", "");
  workspace.append(pencilToggle);

  // Killer cage controls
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
  const killerStatus = document.createElement("p");
  killerStatus.setAttribute("data-killer-status", "");
  killerStatus.setAttribute("role", "status");
  killerStatus.setAttribute("aria-live", "polite");
  killerStatus.setAttribute("aria-atomic", "true");

  killerControls.append(
    cellsCount,
    sumTotal,
    cageSumInput,
    createCageBtn,
    deleteCageBtn,
    killerStatus,
  );
  workspace.append(killerControls);

  // Action buttons & live result panels
  const solveBtn = document.createElement("button");
  solveBtn.type = "button";
  solveBtn.setAttribute("data-solve-btn", "");
  const hintBtn = document.createElement("button");
  hintBtn.type = "button";
  hintBtn.setAttribute("data-hint-btn", "");
  const walkthroughBtn = document.createElement("button");
  walkthroughBtn.type = "button";
  walkthroughBtn.setAttribute("data-walkthrough-btn", "");
  workspace.append(solveBtn, hintBtn, walkthroughBtn);

  const solvePanel = document.createElement("div");
  solvePanel.id = "solve-result-panel";
  solvePanel.setAttribute("aria-live", "polite");
  const hintPanel = document.createElement("div");
  hintPanel.id = "hint-result-panel";
  hintPanel.setAttribute("aria-live", "polite");
  const ocrPanel = document.createElement("div");
  ocrPanel.id = "ocr-result-panel";
  ocrPanel.setAttribute("aria-live", "polite");
  workspace.append(solvePanel, hintPanel, ocrPanel);

  // Toast region
  const toastRegion = document.createElement("div");
  toastRegion.id = "toast-region";
  toastRegion.setAttribute("aria-live", "polite");

  document.body.replaceChildren(workspace, toastRegion);
}

describe("WCAG 2.2 AA Accessibility & Keyboard/Screen-Reader Support", () => {
  let cleanup: (() => void) | null = null;

  beforeEach(() => {
    mountA11yWorkspaceFixture();
    cleanup = initSudokuWorkspace(document);
  });

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it("renders ARIA grid roles, row/column counts, and 1-indexed row/column indices", () => {
    const grid = document.querySelector<HTMLElement>("[data-sudoku-grid]");
    expect(grid?.getAttribute("role")).toBe("grid");
    expect(grid?.getAttribute("aria-label")).toBe("9 by 9 Sudoku board");
    expect(grid?.getAttribute("aria-rowcount")).toBe("9");
    expect(grid?.getAttribute("aria-colcount")).toBe("9");

    const rows = document.querySelectorAll<HTMLElement>('[data-sudoku-grid] [role="row"]');
    expect(rows).toHaveLength(9);
    expect(rows[0]?.getAttribute("aria-rowindex")).toBe("1");
    expect(rows[8]?.getAttribute("aria-rowindex")).toBe("9");

    const cells = document.querySelectorAll<HTMLButtonElement>('[data-sudoku-grid] [role="gridcell"]');
    expect(cells).toHaveLength(81);
    expect(cells[0]?.getAttribute("aria-rowindex")).toBe("1");
    expect(cells[0]?.getAttribute("aria-colindex")).toBe("1");
    expect(cells[0]?.tabIndex).toBe(0);
    expect(cells[1]?.tabIndex).toBe(-1);

    // Row 2, Column 3 is flat index 11
    expect(cells[11]?.getAttribute("aria-rowindex")).toBe("2");
    expect(cells[11]?.getAttribute("aria-colindex")).toBe("3");
  });

  it("builds descriptive cell aria-labels for values, pencil marks, conflicts, OCR, and Killer cages", () => {
    const killerLabel = buildCellAriaLabel({
      row: 0,
      col: 1,
      value: 0,
      origin: "empty",
      cornerNotes: new Set<number>(),
      centerNotes: new Set<number>(),
      isConflict: false,
      isMistake: false,
      isLowConfidence: false,
      cage: {
        id: 1,
        targetSum: 15,
        cells: [
          { row: 0, col: 0 },
          { row: 0, col: 1 },
          { row: 1, col: 1 },
        ],
      },
    });
    expect(killerLabel).toBe("Row 1 Column 2, empty, Cage sum 15 with 3 cells");

    const richLabel = buildCellAriaLabel({
      row: 2,
      col: 4,
      value: 0,
      origin: "empty",
      cornerNotes: new Set<number>([1, 4]),
      centerNotes: new Set<number>([7]),
      isConflict: false,
      isMistake: false,
      isLowConfidence: true,
      cage: null,
    });
    expect(richLabel).toContain("Row 3 Column 5");
    expect(richLabel).toContain("empty");
    expect(richLabel).toContain("corner pencil marks 1 4");
    expect(richLabel).toContain("center pencil marks 7");
    expect(richLabel).toContain("low confidence");

    const conflictLabel = buildCellAriaLabel({
      row: 0,
      col: 0,
      value: 5,
      origin: "given",
      cornerNotes: new Set<number>(),
      centerNotes: new Set<number>(),
      isConflict: true,
      isMistake: false,
      isLowConfidence: false,
      cage: null,
    });
    expect(conflictLabel).toBe("Row 1 Column 1, given 5, conflict");
  });

  it("dynamically updates cell aria-label, aria-invalid, and polite live region on conflicts", () => {
    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    const liveRegion = document.querySelector<HTMLElement>("[data-a11y-status]");
    const cell0 = document.querySelector<HTMLButtonElement>('[data-cell-index="0"]');
    const cell1 = document.querySelector<HTMLButtonElement>('[data-cell-index="1"]');

    expect(cell0?.getAttribute("aria-label")).toBe("Row 1 Column 1, empty");

    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "7", bubbles: true }));
    expect(cell0?.getAttribute("aria-label")).toBe("Row 1 Column 1, value 7");
    expect(cell0?.hasAttribute("aria-invalid")).toBe(false);

    // Move right to R1C2 and enter duplicate 7 -> triggers conflict & live validation announcement
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "7", bubbles: true }));

    expect(cell1?.getAttribute("aria-label")).toBe("Row 1 Column 2, value 7, conflict");
    expect(cell1?.getAttribute("aria-invalid")).toBe("true");
    expect(liveRegion?.textContent).toContain("Conflict at Row 1 Column 2 with value 7");
  });

  it("supports complete keyboard-only Killer cage creation (Shift+Arrow, Space, C, Enter, Escape)", () => {
    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    const killerBtn = document.querySelector<HTMLButtonElement>('[data-variant-btn="killer"]');
    const cageSumInput = document.querySelector<HTMLInputElement>("[data-cage-sum-input]");
    const killerStatus = document.querySelector<HTMLElement>("[data-killer-status]");
    const liveRegion = document.querySelector<HTMLElement>("[data-a11y-status]");
    const cell0 = document.querySelector<HTMLButtonElement>('[data-cell-index="0"]');
    const cell1 = document.querySelector<HTMLButtonElement>('[data-cell-index="1"]');
    const cell10 = document.querySelector<HTMLButtonElement>('[data-cell-index="10"]');

    // Switch to Killer mode
    killerBtn?.click();

    // Anchor on R1C1 and extend with Shift+ArrowRight -> R1C2, Shift+ArrowDown -> R2C2, Shift+ArrowRight -> R2C3
    cell0?.focus();
    cell0?.dispatchEvent(new KeyboardEvent("keydown", { key: " ", code: "Space", bubbles: true }));
    expect(killerStatus?.textContent).toContain("anchored in selection");

    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", shiftKey: true, bubbles: true }),
    );
    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowDown", shiftKey: true, bubbles: true }),
    );
    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", shiftKey: true, bubbles: true }),
    );
    expect(document.querySelectorAll(".cell-selected")).toHaveLength(4);

    // Press Space on the 4th cell (R2C3) to toggle it out of the selection -> leaves 3 cells (R1C1, R1C2, R2C2)
    const cell11 = document.querySelector<HTMLButtonElement>('[data-cell-index="11"]');
    cell11?.dispatchEvent(new KeyboardEvent("keydown", { key: " ", code: "Space", bubbles: true }));
    expect(document.querySelectorAll(".cell-selected")).toHaveLength(3);
    expect(killerStatus?.textContent).toContain("3 cells selected");

    // Press 'c' in Killer mode -> focuses cage sum input
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "c", bubbles: true }));
    expect(document.activeElement).toBe(cageSumInput);
    expect(liveRegion?.textContent).toContain("Selected 3 cells for Killer cage");

    // Enter sum 15 and press Enter -> creates cage and updates cell aria-labels
    if (cageSumInput !== null) {
      cageSumInput.value = "15";
      cageSumInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    }

    expect(killerStatus?.textContent).toContain("Created 3-cell cage (sum 15)");
    expect(cell1?.getAttribute("aria-label")).toBe(
      "Row 1 Column 2, empty, Cage sum 15 with 3 cells",
    );
    expect(cell0?.getAttribute("aria-label")).toBe(
      "Row 1 Column 1, empty, Cage sum 15 with 3 cells",
    );
    expect(cell10?.getAttribute("aria-label")).toBe(
      "Row 2 Column 2, empty, Cage sum 15 with 3 cells",
    );
    // Cage sum badge should be aria-hidden so screen readers don't duplicate the sum
    const sumBadge = cell0?.querySelector<HTMLElement>("[data-cage-sum-badge]");
    expect(sumBadge?.getAttribute("aria-hidden")).toBe("true");

    // Escape clears multi-cell selection back to 1 cell
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.querySelectorAll(".cell-selected")).toHaveLength(1);
    expect(killerStatus?.textContent).toBe("Selection cleared.");
  });

  it("cancels Killer cage entry on Escape inside the cage sum input", () => {
    const workspace = document.querySelector<HTMLElement>("[data-sudoku-workspace]");
    const killerBtn = document.querySelector<HTMLButtonElement>('[data-variant-btn="killer"]');
    const cageSumInput = document.querySelector<HTMLInputElement>("[data-cage-sum-input]");
    const killerStatus = document.querySelector<HTMLElement>("[data-killer-status]");

    killerBtn?.click();
    workspace?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", shiftKey: true, bubbles: true }),
    );
    workspace?.dispatchEvent(new KeyboardEvent("keydown", { key: "c", bubbles: true }));

    if (cageSumInput !== null) {
      cageSumInput.value = "12";
      cageSumInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    }

    expect(cageSumInput?.value).toBe("");
    expect(document.querySelectorAll(".cell-selected")).toHaveLength(1);
    expect(killerStatus?.textContent).toContain("Cage creation cancelled");
  });

  it("announces async solve status and hint text in polite live regions", async () => {
    const liveRegion = document.querySelector<HTMLElement>("[data-a11y-status]");
    const solveBtn = document.querySelector<HTMLButtonElement>("[data-solve-btn]");
    const hintBtn = document.querySelector<HTMLButtonElement>("[data-hint-btn]");

    const pendingSolveHtml = `
      <article role="status" data-job-pending data-job-status="queued" data-poll-url="">
        <p>Solving in background…</p>
      </article>
    `;
    const hintHtml = `
      <article data-hint-panel>
        <p>Row 1 Column 1 must be 5.</p>
        <script id="hint-step-data" type="application/json">
          ${JSON.stringify({
            technique: "naked_single",
            explanation: "Row 1 Column 1 has only candidate 5.",
            highlight_cells: [[0, 0]],
            placements: [{ row: 0, col: 0, digit: 5 }],
            eliminations: [],
          })}
        </script>
      </article>
    `;

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(pendingSolveHtml, {
          status: 202,
          headers: { "Content-Type": "text/html" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(hintHtml, {
          status: 200,
          headers: { "Content-Type": "text/html" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    solveBtn?.click();
    await flushAsyncWork();
    expect(liveRegion?.textContent).toContain("Solving puzzle in background (queued)");

    hintBtn?.click();
    await flushAsyncWork();
    expect(liveRegion?.textContent).toContain("Row 1 Column 1 has only candidate 5.");
  });

  it("enforces WCAG 2.2 AA contrast, focus-visible outlines, reduced motion, and strict CSP", () => {
    const cssPath = fileURLToPath(new URL("../src/styles/main.css", import.meta.url));
    const css = readFileSync(cssPath, "utf8");

    // Focus-visible outlines and prefers-reduced-motion rules
    expect(css).toContain(".sudoku-cell:focus-visible");
    expect(css).toContain(":focus-visible");
    expect(css).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)/);
    expect(css).toContain("transition-duration: 0.01ms !important");
    expect(css).toContain("animation-duration: 0.01ms !important");

    // WCAG 2.2 AA contrast ratios (>= 4.5:1 for normal text in light & dark modes)
    const white: readonly [number, number, number] = [255, 255, 255];
    const darkBg: readonly [number, number, number] = [2, 6, 23];

    // Light mode .cell-mistake: rgb(185 28 28) on rgb(254 226 226 / 0.85)
    expect(css).toContain("color: rgb(185 28 28);");
    const mistakeLightBg = alphaBlend([254, 226, 226], white, 0.85);
    expect(contrastRatio([185, 28, 28], mistakeLightBg)).toBeGreaterThanOrEqual(4.5);

    // Light mode .cell-user & .cell-solved on white
    expect(contrastRatio([67, 56, 202], white)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio([4, 120, 87], white)).toBeGreaterThanOrEqual(4.5);

    // Dark mode .cell-user rgb(165 180 252) & .pencil-corner rgb(203 213 225) on dark selected cell
    expect(css).toContain("color: rgb(165 180 252);");
    expect(css).toContain("color: rgb(203 213 225);");
    const darkSelectedBg = alphaBlend([55, 48, 163], darkBg, 0.6);
    expect(contrastRatio([165, 180, 252], darkSelectedBg)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio([203, 213, 225], darkSelectedBg)).toBeGreaterThanOrEqual(4.5);

    // Template ARIA & strict Django 6.0 CSP checks
    const templatePath = fileURLToPath(
      new URL("../../src/templates/puzzles/workspace.html", import.meta.url),
    );
    const template = readFileSync(templatePath, "utf8");
    expect(template).toContain('role="grid"');
    expect(template).toContain('aria-rowindex="');
    expect(template).toContain('aria-colindex="');
    expect(template).toContain('id="workspace-live-region"');
    expect(template).toContain('data-killer-status');
    expect(template).toContain('aria-live="polite"');

    // Zero inline executable scripts, inline style=, or inline on*= attributes
    expect(template).not.toMatch(/<script(?![^>]*type="application\/json")/i);
    expect(template).not.toMatch(/\sstyle=/i);
    expect(template).not.toMatch(/\son[a-z]+=/i);
  });
});
