/**
 * Main Vite entry module for the Sudoku & Killer Sudoku Solver frontend.
 *
 * Imports the Tailwind CSS v4 stylesheet and bootstraps CSP-safe client
 * controllers for dark/light theming, Django 6.0 template partials, the
 * interactive Sudoku workspace, and the Killer Combination Calculator.
 */

import "./styles/main.css";
import { initPartialTriggers } from "./partials";
import {
  initCombinationCalculator,
  initSudokuWorkspace,
} from "./sudoku/workspaceController";
import { initThemeToggle } from "./theme";

/**
 * Initializes all interactive frontend controllers on the provided document.
 *
 * @param root - Target document to wire controllers against. Defaults to `document`.
 * @returns Cleanup callback that detaches registered event listeners and timers.
 */
export function bootstrap(root: Document = document): () => void {
  const cleanupTheme = initThemeToggle(root);
  const cleanupPartials = initPartialTriggers(root);
  const cleanupWorkspace = initSudokuWorkspace(root);
  const cleanupCombinations = initCombinationCalculator(root);

  return (): void => {
    cleanupWorkspace();
    cleanupCombinations();
    cleanupPartials();
    cleanupTheme();
  };
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener(
      "DOMContentLoaded",
      () => {
        bootstrap(document);
      },
      { once: true },
    );
  } else {
    bootstrap(document);
  }
}
