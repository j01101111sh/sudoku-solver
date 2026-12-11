/**
 * Vitest 5 unit test configuration using the Happy DOM browser environment.
 *
 * Configures a `http://localhost:8000` origin so `document.cookie`,
 * `localStorage`, and relative partial URLs behave identically to Django.
 */

import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "happy-dom",
    environmentOptions: {
      happyDOM: {
        url: "http://localhost:8000",
      },
    },
    include: ["tests/**/*.test.ts"],
    clearMocks: true,
    restoreMocks: true,
  },
});
