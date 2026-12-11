/**
 * Vitest unit tests for the CSP-safe theme controller (`src/theme.ts`).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  applyTheme,
  DARK_THEME_CLASS,
  getInitialTheme,
  initThemeToggle,
  THEME_STORAGE_KEY,
  toggleTheme,
} from "../src/theme";

/**
 * No-op callback helper compatible with overloaded `EventTarget` listener types.
 */
function noop(): void {
  // Intentionally empty for MediaQueryList test doubles.
}

/**
 * Stubs `window.matchMedia` to simulate a light or dark OS color-scheme preference.
 *
 * @param prefersDark - Whether `(prefers-color-scheme: dark)` should match.
 */
function mockPrefersColorScheme(prefersDark: boolean): void {
  vi.spyOn(window, "matchMedia").mockImplementation((query: string): MediaQueryList => {
    const matches = query === "(prefers-color-scheme: dark)" && prefersDark;
    return {
      matches,
      media: query,
      onchange: null,
      addListener: noop,
      removeListener: noop,
      addEventListener: noop,
      removeEventListener: noop,
      dispatchEvent: () => false,
    };
  });
}

/**
 * Builds a `Storage` test double whose read and write methods throw `DOMException`.
 *
 * @returns Throwing `Storage` mock simulating restricted browser storage access.
 */
function createThrowingStorage(): Storage {
  return {
    length: 0,
    clear(): void {
      throw new DOMException("Storage unavailable", "SecurityError");
    },
    getItem(): string | null {
      throw new DOMException("Storage unavailable", "SecurityError");
    },
    key(): string | null {
      return null;
    },
    removeItem(): void {
      throw new DOMException("Storage unavailable", "SecurityError");
    },
    setItem(): void {
      throw new DOMException("Storage unavailable", "QuotaExceededError");
    },
  };
}

/**
 * Appends a theme toggle button to `document.body` without inline scripts or styles.
 *
 * @param label - Accessible button text label.
 * @returns Newly created toggle button element.
 */
function mountThemeButton(label = "Toggle theme"): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.setAttribute("data-theme-toggle", "");
  button.textContent = label;
  document.body.append(button);
  return button;
}

describe("theme controller", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    document.documentElement.className = "";
    delete document.documentElement.dataset.theme;
    document.body.replaceChildren();
    mockPrefersColorScheme(false);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("reads persisted dark theme from localStorage ahead of OS preference", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    mockPrefersColorScheme(false);

    expect(getInitialTheme()).toBe("dark");
  });

  it("reads persisted light theme from localStorage ahead of OS dark preference", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    mockPrefersColorScheme(true);

    expect(getInitialTheme()).toBe("light");
  });

  it("falls back to prefers-color-scheme when localStorage is empty or invalid", () => {
    mockPrefersColorScheme(true);
    expect(getInitialTheme()).toBe("dark");

    localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    expect(getInitialTheme()).toBe("dark");

    mockPrefersColorScheme(false);
    expect(getInitialTheme()).toBe("light");
  });

  it("falls back gracefully when localStorage throws security errors", () => {
    vi.stubGlobal("localStorage", createThrowingStorage());
    mockPrefersColorScheme(true);

    expect(getInitialTheme()).toBe("dark");
    expect(() => applyTheme("dark")).not.toThrow();
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(true);
  });

  it("applies dark and light classes, aria-pressed state, and persists without inline styles", () => {
    const button = mountThemeButton();

    applyTheme("dark");
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(true);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.hasAttribute("style")).toBe(false);
    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    applyTheme("light", document, false);
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(false);
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
  });

  it("toggles between light and dark themes and persists the updated selection", () => {
    const button = mountThemeButton();
    applyTheme("light", document, false);

    const first = toggleTheme();
    expect(first).toBe("dark");
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(true);
    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    const second = toggleTheme();
    expect(second).toBe("light");
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(false);
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("wires multiple [data-theme-toggle] buttons and respects cleanup", () => {
    mockPrefersColorScheme(true);
    const primaryToggle = mountThemeButton("Primary toggle");
    const mobileToggle = mountThemeButton("Mobile toggle");

    const cleanup = initThemeToggle(document);

    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(true);
    expect(primaryToggle.getAttribute("aria-pressed")).toBe("true");
    expect(mobileToggle.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();

    primaryToggle.click();
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(false);
    expect(primaryToggle.getAttribute("aria-pressed")).toBe("false");
    expect(mobileToggle.getAttribute("aria-pressed")).toBe("false");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

    cleanup();
    mobileToggle.click();
    expect(document.documentElement.classList.contains(DARK_THEME_CLASS)).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });
});
