/**
 * Vite 8 build and dev-server configuration for Django 6.0 static assets.
 *
 * Outputs hashed production bundles and `.vite/manifest.json` into
 * `../src/static_build` under the `/static/` base URL for WhiteNoise and
 * Django's `{% vite_asset %}` template tag.
 */

import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

const frontendDir = dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  base: "/static/",
  publicDir: false,
  plugins: [tailwindcss()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    origin: "http://localhost:5173",
    cors: true,
  },
  build: {
    outDir: resolve(frontendDir, "../src/static_build"),
    emptyOutDir: true,
    manifest: ".vite/manifest.json",
    rolldownOptions: {
      input: {
        main: resolve(frontendDir, "src/main.ts"),
      },
    },
  },
});
