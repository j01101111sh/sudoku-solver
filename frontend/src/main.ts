/**
 * Main Vite entry module for the Sudoku & Killer Sudoku Solver frontend.
 *
 * Imports the Tailwind CSS v4 stylesheet and bootstraps CSP-safe client
 * controllers for dark/light theming and Django 6.0 template partials.
 */

import "./styles/main.css";
import { initPartialTriggers } from "./partials";
import { initThemeToggle } from "./theme";

/**
 * Initializes all interactive frontend controllers on the provided document.
 *
 * @param root - Target document to wire controllers against. Defaults to `document`.
 * @returns Cleanup callback that detaches registered event listeners.
 */
export function bootstrap(root: Document = document): () => void {
  const cleanupTheme = initThemeToggle(root);
  const cleanupPartials = initPartialTriggers(root);

  return (): void => {
    cleanupTheme();
    cleanupPartials();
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
