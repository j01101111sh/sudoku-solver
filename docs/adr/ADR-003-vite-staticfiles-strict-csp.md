# ADR-003: Vite 8 + Tailwind CSS v4 with Django Staticfiles & Strict Native CSP

- **Status**: Accepted
- **Date**: 2026-12-12
- **Deciders**: Core Architecture Team

## Context

The Sudoku & Killer Sudoku Solver web UI requires a rich, low-latency interactive 9×9 board (keyboard navigation, pencil marks, cage drawing, step-by-step walkthrough highlighting, and Play Mode timers) alongside server-rendered Django 6.0 templates for SEO, print layouts, authentication, and progressive enhancement.

At the same time, the application must enforce a strict Content Security Policy (CSP) with **zero `'unsafe-inline'` scripts or styles** and **zero `'unsafe-eval'`**, leveraging Django 6.0's built-in `ContentSecurityPolicyMiddleware` and `django.template.context_processors.csp` (`csp_nonce`).

## Decision

Combine **Vite 8** (Rolldown bundler) + **TypeScript 7.0** + **Tailwind CSS v4** (`@tailwindcss/vite`) with Django's standard `staticfiles` + **WhiteNoise** (`CompressedManifestStaticFilesStorage`) and a custom CSP-aware `{% vite_asset %}` template tag (`src/config/templatetags/vite_tags.py`):

1. **Build pipeline (`frontend/vite.config.ts`)**:
   - Production builds (`npm run build`) emit content-hashed ES modules, CSS bundles, and `.vite/manifest.json` into `src/static_build/` with `base: "/static/"`.
   - The multi-stage `Dockerfile` builds frontend assets in the `node:22-slim` stage (scanning `src/templates/` for Tailwind v4 utility classes), copies `src/static_build/` into the `python:3.14-slim` runtime stage, and runs `manage.py collectstatic --noinput` as non-root `appuser`.
2. **Template integration (`{% vite_asset "src/main.ts" %}`)**:
   - In production (`VITE_DEV_MODE=false`), `vite_asset` reads and caches `.vite/manifest.json`, resolves CSS and JS URLs through Django's `static()` storage (WhiteNoise), and attaches `nonce="{{ csp_nonce }}"` to every emitted `<script type="module">` and `<link rel="stylesheet">` tag.
   - In local development (`VITE_DEV_MODE=true`), `vite_asset` emits nonce-bearing module tags pointing to `VITE_DEV_SERVER_URL` (`/@vite/client` and the entry module) for instant HMR.
3. **Strict native Django 6.0 CSP (`src/config/settings/base.py`)**:
   - `django.middleware.csp.ContentSecurityPolicyMiddleware` enforces `SECURE_CSP` (or `SECURE_CSP_REPORT_ONLY` when `CSP_REPORT_ONLY=true`) built by `build_csp_policy()`:
     - `default-src 'self'`
     - `script-src 'self' 'nonce-<per-request>'`
     - `style-src 'self' 'nonce-<per-request>'`
     - `img-src 'self' data:`
     - `font-src 'self'`
     - `connect-src 'self'`
     - `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, `form-action 'self'`
     - `report-uri /csp-report/` (ingested and sanitized by `config.views.csp_report`, capped at 16 KiB).
   - Local dev mode (`config/settings/local.py`) extends `script-src`, `style-src`, and `connect-src` with the Vite dev server HTTP/WebSocket origins only when `VITE_DEV_MODE=true`.
   - Page bootstrap data is passed via `<script type="application/json">` (`json_script`) rather than inline executable JavaScript, keeping `unsafe-inline` completely disabled.

## Alternatives Considered

### 1. Full Single-Page Application (React/Next.js) separated from Django
- **Pros**: Rich client-side routing ecosystem.
- **Cons**: Duplicates routing, auth/CSRF handling, SSR complexity, and requires operating a second Node.js server in production. Django templates + focused TypeScript modules deliver faster first paint, simpler deployment (single Gunicorn container), and built-in CSRF/session security.

### 2. Third-party `django-csp` + `django-vite` packages
- **Pros**: Off-the-shelf integration for older Django versions.
- **Cons**: Django 6.0 ships first-class `ContentSecurityPolicyMiddleware` and `csp_nonce` natively. Maintaining a ~225-line `vite_tags.py` module avoids external dependency lag against Django 6.0 and Vite 8 while guaranteeing every emitted tag includes the request's `csp_nonce`.

### 3. CDN-hosted CSS/JS without a bundler
- **Pros**: No Node.js build stage.
- **Cons**: Weakens CSP (`script-src`/`style-src` must trust external origins), forfeits TypeScript 7.0 static type-checking and Vitest unit testing, and prevents Tailwind CSS v4 tree-shaking.

## Consequences

### Positive
- **Zero-trust client security**: Strict nonce-based CSP eliminates inline script/style XSS vectors with native Django 6.0 middleware and violation reporting at `/csp-report/`.
- **Single production runtime**: No Node.js process runs in production; WhiteNoise serves pre-compressed, immutable content-hashed assets directly from Gunicorn or behind a CDN.
- **Fast developer experience**: Vite 8 HMR and Tailwind CSS v4 run seamlessly alongside Django `runserver` in Docker Compose and local workflows.

### Negative
- **Discipline against inline handlers**: Templates and TypeScript code must never use inline `onclick="..."`, `style="..."` attributes, or `eval()`. Dynamic board styling uses CSS classes and `data-*` attributes instead.
- **Two-stage build**: Production Docker images require a `node:22-slim` build stage before `collectstatic`.
