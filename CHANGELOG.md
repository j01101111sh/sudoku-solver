# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Community and governance documentation: `CONTRIBUTING.md`, `SECURITY.md`, and `CHANGELOG.md`.

### Changed

- Configured Django 6.1's `MAILERS` setting explicitly (SMTP, same as before) and enabled `WHITENOISE_AUTOREFRESH` in test settings, removing the 94 warnings printed by every pytest run.
- The Python test suite now runs in parallel across all CPU cores via `pytest-xdist` (`-n auto` in the pytest `addopts`); pass `-n 0` to run serially.
- Upgraded the runtime from Python 3.14 to Python 3.15 across `pyproject.toml` (`requires-python`, Ruff `target-version`, ty), CI, the Docker base images (`python:3.15-slim`), tests, and documentation. Supersedes Dependabot PR #56.

## [1.0.0] - 2026-12-14

Initial production-ready release delivering Epics 1 through 7 of the Sudoku & Killer Sudoku Solver platform.

### Added

#### Epic 1 — Foundation Stack & CI/CD
- Django 6.0 project scaffold (`src/config`, `src/accounts`, `src/puzzles`) on Python 3.14 managed with `uv`.
- Frontend asset pipeline (`frontend/`) built with TypeScript 7.0 (strict mode), Tailwind CSS v4, Vite 8, and Vitest, integrated via custom Django Vite manifest/HMR template tags.
- PostgreSQL 17 and Redis 7 service integration with WhiteNoise compressed manifest static file serving.
- Multi-stage non-root `Dockerfile` (UID/GID `10001`) and Docker Compose setups (`compose.yaml`, `compose.override.yaml`, `compose.prod.yaml`).
- Health and readiness endpoints (`/healthz/`, `/readyz/`).
- GitHub Actions CI pipeline enforcing Ruff lint/format, `ty` strict type checking, `pytest` with coverage gates, TypeScript/Vitest/Vite checks, and Docker build smoke checks.

#### Epic 2 — Pure-Python Solver Engine & CLI
- Zero-dependency `sudoku_engine` package supporting Classic 9x9 Sudoku and Killer Sudoku.
- Exact-cover (Algorithm X / DLX) solver paired with constraint propagation and Killer cage-sum partitioning.
- Human-readable step-by-step logical strategy solver, hint generator, and puzzle difficulty grading.
- Unique-solution puzzle generator and deterministic puzzle fingerprinting.
- Command-line interface exposed as `sudoku-solve` (`sudoku_engine.cli:main`).

#### Epic 3 — Persistence, Caching & Django 6.0 Background Tasks
- PostgreSQL persistence models for puzzles, asynchronous solve jobs, play sessions, daily challenges, and saved user puzzles.
- Redis-backed solve result caching and sliding-window rate limiting (`src/puzzles/services/rate_limit.py`).
- Django 6.0 `django.tasks` background execution via `django-tasks-rq` across dedicated `default`, `solver`, `generator`, and `ocr` queues.

#### Epic 4 — Interactive Solver Workspace UI
- Interactive Classic and Killer Sudoku workspace with 9x9 grid editing, keyboard navigation, and live conflict highlighting.
- Killer cage builder with visual cage boundaries, sum labels, and real-time cage-sum validation.
- Candidate / pencil-mark overlays, step-by-step hint and solution walkthrough controls, and undo/redo history.

#### Epic 5 — Play Mode, Import/Export Hub, Sharing, Daily Challenges & Accounts
- Dedicated Play Mode with elapsed timer, mistake tracking, auto-candidate toggles, and progress persistence.
- Multi-format Import/Export hub supporting 81-character strings, SDK/SDM text formats, JSON payloads, and print-friendly / SVG exports.
- Cryptographically signed shareable puzzle links (`secrets`-generated slugs) and print layouts.
- Daily Challenges rotation and optional user accounts (`accounts.User`) with personal saved puzzle libraries.

#### Epic 6 — Public REST API v1, Composable Variants & Async OCR Import
- Versioned public REST API under `/api/v1/` with OpenAPI schema generation and RFC 9457 `application/problem+json` error responses.
- Salted SHA-256 `APIKey` authentication (`Authorization: Bearer` / `X-API-Key`) with tiered per-minute Redis sliding-window rate limits and `X-RateLimit-*` headers.
- Composable Sudoku variant constraints (Diagonal/X, Anti-Knight, Anti-King, Non-Consecutive) across engine and API.
- Asynchronous OCR image import pipeline with magic-byte validation (PNG, JPEG, WebP), 5 MiB upload cap, pure-Python EXIF/metadata stripping, per-cell confidence scoring, low-confidence review highlighting, and unconditional temporary-file cleanup.

#### Epic 7 — Accessibility, Security Hardening, Observability & Documentation
- WCAG 2.2 AA accessibility compliance across templates and interactive grid controls (ARIA roles/live regions, keyboard focus management, high-contrast palettes, reduced-motion support).
- Strict Django 6.0 `ContentSecurityPolicyMiddleware` with per-request `csp_nonce`, `/csp-report/` ingestion, and zero inline scripts/styles.
- Hardened `config.settings.prod` deployment profile verified via `manage.py check --deploy --fail-level WARNING` in CI and container smoke checks.
- `RequestCorrelationMiddleware` (`X-Request-ID` sanitization/propagation) and structured JSON logging (`config.logging_utils`).
- Automated `pip-audit` and `npm audit --audit-level=high` security gates in CI.
- Comprehensive operational and developer documentation: `docs/local-hosting.md`, `docs/runbook.md`, `docs/killer-format.md`, and architecture decision records in `docs/adr/`.

[Unreleased]: https://github.com/j01101111sh/sudoku-solver/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/j01101111sh/sudoku-solver/releases/tag/v1.0.0
