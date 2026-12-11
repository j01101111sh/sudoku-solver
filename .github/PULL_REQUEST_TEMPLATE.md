## Summary

<!-- Describe what this PR changes and why. -->

## Linked Issues

<!-- Use closing keywords for subtasks (e.g., `Closes #12`) and reference the parent Epic (e.g., `Part of #1`). -->

- Closes #
- Part of #

## Type of Change

- [ ] Feature (`type:feature`)
- [ ] Bug fix (`bug`)
- [ ] Chore / Tooling / Infrastructure (`type:chore`)
- [ ] Security hardening (`type:security`)
- [ ] Performance optimization (`type:perf`)
- [ ] Documentation / Accessibility (`documentation` / `accessibility`)

## Verification & Testing Notes

<!-- List the commands run, key test cases added, and screenshots (if UI changed). -->

## Global Definition of Done (DoD)

> Every PR **must** satisfy all applicable items from [Section 4 of `docs/project-plan.md`](https://github.com/j01101111sh/sudoku-solver/blob/main/docs/project-plan.md#4-global-definition-of-done-dod) before merge.

### Code Quality & Static Analysis
- [ ] `uv run ruff check .` and `uv run ruff format --check .` pass with zero warnings/errors.
- [ ] `uv run ty check` passes cleanly under strict configuration with zero unannotated public interfaces.
- [ ] Frontend changes pass TypeScript 7.0 strict type checking (`tsc --noEmit`), linting, and production bundle compilation cleanly (or N/A if no frontend changes).

### Engineering & Security Conventions
- [ ] **Docstrings everywhere**: Every module, class, method, and function — **including all unit tests** — includes a clear Google-style docstring (enforced by Ruff `D` rules with no `tests/**` exemption on `D103`).
- [ ] **Operational logging**: Uses Python's `logging` module (`logger = logging.getLogger(__name__)`) with meaningful context; zero bare `print()` statements in application code (enforced by Ruff `T20`).
- [ ] **Cryptographic randomness**: Uses Python's `secrets` module for all slugs, share links, job tokens, API keys, and security-sensitive identifiers — never `random` (enforced by Ruff `S311`).
- [ ] **Strict CSP compliance**: No inline `<script>` or `<style>` blocks without Django 6.0 `csp_nonce`; no `unsafe-inline` or `unsafe-eval` in production templates or bundled assets.

### Testing & Verification
- [ ] Unit tests are written alongside all new code using `pytest-django` (and Vitest for TypeScript logic), covering happy paths, boundary conditions, and error states.
- [ ] All tests pass in CI (`uv run pytest`) meeting minimum coverage thresholds: **>=90%** on `sudoku_engine` and **>=85%** on Django apps.
- [ ] Background task code is tested against Django's `ImmediateBackend` / `DummyBackend` and verified for JSON-serializable arguments and idempotency (or N/A if no task changes).

### Container & Documentation Parity
- [ ] Database migrations (if any) are generated, reversible where practical, and tested cleanly against PostgreSQL.
- [ ] Docker local dev (`compose.yaml`) builds and runs cleanly if dependencies, settings, or static build steps changed.
- [ ] Relevant docstrings, `README.md`/ADR notes, and linked GitHub issue checkboxes are updated before merge.
