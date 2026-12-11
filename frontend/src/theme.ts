/**
 * CSP-safe light/dark theme controller backed by `localStorage` and
 * system `prefers-color-scheme` detection.
 *
 * Applies theme state strictly via the `dark` CSS class and semantic data/ARIA
 * attributes without inline `<script>` tags or inline `style` mutations.
 */

/** Supported UI color themes. */
export type Theme = "light" | "dark";

/** `localStorage` key used to persist an explicit user theme selection. */
export const THEME_STORAGE_KEY = "sudoku-solver-theme";

/** CSS class toggled on `document.documentElement` when dark mode is active. */
export const DARK_THEME_CLASS = "dark";

/** Attribute selector identifying interactive theme toggle buttons. */
const THEME_TOGGLE_SELECTOR = "[data-theme-toggle]";

/**
 * Type guard checking whether a string value is a valid {@link Theme}.
 *
 * @param value - Candidate theme value read from storage or attributes.
 * @returns `true` if `value` is `"light"` or `"dark"`.
 */
function isTheme(value: string | null): value is Theme {
  return value === "light" || value === "dark";
}

/**
 * Safely reads the persisted theme preference from `localStorage`.
 *
 * @returns The stored {@link Theme}, or `null` if unavailable or invalid.
 */
function readStoredTheme(): Theme | null {
  try {
    if (typeof localStorage === "undefined") {
      return null;
    }
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return isTheme(stored) ? stored : null;
  } catch {
    return null;
  }
}

/**
 * Safely writes a theme preference to `localStorage`.
 *
 * @param theme - Theme value to persist.
 */
function writeStoredTheme(theme: Theme): void {
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    }
  } catch {
    // Ignore storage errors in restricted or quota-exhausted browsing contexts.
  }
}

/**
 * Synchronizes `aria-pressed` state on all `[data-theme-toggle]` controls.
 *
 * @param theme - Currently active theme.
 * @param root - Document containing the toggle buttons.
 */
function syncToggleButtons(theme: Theme, root: Document): void {
  const pressedValue = theme === "dark" ? "true" : "false";
  const toggles = root.querySelectorAll<HTMLElement>(THEME_TOGGLE_SELECTOR);
  for (const button of toggles) {
    button.setAttribute("aria-pressed", pressedValue);
  }
}

/**
 * Determines the initial UI theme from persisted storage or OS preference.
 *
 * Checks `localStorage` first and falls back to the user's
 * `(prefers-color-scheme: dark)` media query, defaulting to `"light"`.
 *
 * @returns Resolved initial {@link Theme}.
 */
export function getInitialTheme(): Theme {
  const stored = readStoredTheme();
  if (stored !== null) {
    return stored;
  }

  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  return "light";
}

/**
 * Applies the specified theme to the document root and updates toggle button state.
 *
 * @param theme - Theme to activate (`"light"` or `"dark"`).
 * @param root - Target document whose root element is updated. Defaults to `document`.
 * @param persist - Whether to persist the selection in `localStorage`. Defaults to `true`.
 */
export function applyTheme(
  theme: Theme,
  root: Document = document,
  persist = true,
): void {
  const rootElement = root.documentElement;
  rootElement.classList.toggle(DARK_THEME_CLASS, theme === "dark");
  rootElement.dataset.theme = theme;
  syncToggleButtons(theme, root);

  if (persist) {
    writeStoredTheme(theme);
  }
}

/**
 * Toggles between `"light"` and `"dark"` themes and persists the new choice.
 *
 * @param root - Target document to toggle. Defaults to `document`.
 * @returns Newly active {@link Theme}.
 */
export function toggleTheme(root: Document = document): Theme {
  const isCurrentlyDark = root.documentElement.classList.contains(DARK_THEME_CLASS);
  const nextTheme: Theme = isCurrentlyDark ? "light" : "dark";
  applyTheme(nextTheme, root, true);
  return nextTheme;
}

/**
 * Applies the initial theme and binds click handlers to `[data-theme-toggle]` buttons.
 *
 * Initial theme application does not overwrite `localStorage` so OS preference
 * changes continue to apply until the user explicitly toggles the theme.
 *
 * @param root - Target document to initialize. Defaults to `document`.
 * @returns Cleanup function that removes the bound click event listeners.
 */
export function initThemeToggle(root: Document = document): () => void {
  const initialTheme = getInitialTheme();
  applyTheme(initialTheme, root, false);

  const buttons = Array.from(root.querySelectorAll<HTMLElement>(THEME_TOGGLE_SELECTOR));
  const handleClick = (): void => {
    toggleTheme(root);
  };

  for (const button of buttons) {
    button.addEventListener("click", handleClick);
  }

  return (): void => {
    for (const button of buttons) {
      button.removeEventListener("click", handleClick);
    }
  };
}
