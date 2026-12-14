# Contributing to Sudoku & Killer Sudoku Solver

Thank you for your interest in contributing! This guide covers local setup, our branch and pull request workflow, code quality standards enforced in CI, strict Content Security Policy (CSP) rules, and Django migration guidelines.

## Local Development Setup

For full local environment setup instructions (native `uv` + Node 22 or Docker Compose), see **[docs/local-hosting.md](docs/local-hosting.md)**.

In brief, you will need:

- **Python 3.15** (`>=3.15,<3.16`) managed with **[uv](https://docs.astral.sh/uv/)**
- **Node.js 22** (`>=22.12.0`) and **npm** for the `frontend/` workspace (TypeScript 7.0, Tailwind CSS v4, Vite 8, Vitest)
- **PostgreSQL 17** and **Redis 7** (or Docker Compose via `compose.yaml`)

Quick bootstrap:

```bash
uv sync --dev
cd frontend && npm ci
```

## Branch & Pull Request Workflow

1. **Create a focused branch** from `main` using a descriptive prefix:
   - `feat/<short-topic>` for new features
   - `fix/<short-topic>` for bug fixes
   - `docs/<short-topic>` for documentation updates
   - `chore/<short-topic>` for tooling, dependencies, or refactoring
2. **Use Conventional Commits** for commit messages and PR titles, for example:
   - `feat(solver): add X-wing elimination strategy`
   - `fix(api): return 413 when JSON payload exceeds 64 KiB`
   - `docs: update local hosting troubleshooting steps`
   - `chore(ci): bump setup-uv action version`
3. **Link related issues** in your pull request description using the PR template (`.github/PULL_REQUEST_TEMPLATE.md`):
   - Use `Closes #<issue>` for issues resolved by the PR.
   - Use `Part of #<epic>` when contributing to a larger epic.
4. **Keep PRs focused and verifiable**:
   - Include unit tests (`pytest-django` for Python, `vitest` for TypeScript) covering happy paths, boundary conditions, and error states.
   - Ensure every CI check passes before requesting review.

## Engineering & Code Quality Standards

All checks below run automatically in `.github/workflows/ci.yml` on every pull request and push to `main`. Run them locally before opening a PR.

### Python (Backend & Solver Engine)

Configuration lives in `pyproject.toml` (`target-version = "py315"`, `line-length = 100`).

| Check | Command | What It Enforces |
| --- | --- | --- |
| **Ruff lint** | `uv run ruff check .` | `E`, `F`, `I`, `UP`, `B`, `SIM`, `D`, `T20`, `S` rules across `src/` and `tests/` |
| **Ruff format** | `uv run ruff format --check .` | Consistent formatting (run `uv run ruff format .` to auto-format) |
| **Type checking** | `uv run ty check` | Strict Python 3.15 static typing across `src/` and `tests/` |
| **Tests & coverage** | `uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=85` | All tests pass against PostgreSQL 17 + Redis 7 with `>=85%` coverage on `src/` (target `>=90%` on `sudoku_engine`). Runs in parallel across all CPU cores via `pytest-xdist`; pass `-n 0` to run serially |
| **Deploy security check** | `DJANGO_SETTINGS_MODULE=config.settings.prod DJANGO_SECRET_KEY=<64+ char key> ALLOWED_HOSTS=example.com uv run python src/manage.py check --deploy --fail-level WARNING` | Zero Django deployment security warnings |
| **Dependency audit** | `uv run --with pip-audit pip-audit --skip-editable --desc on` | No known vulnerable Python packages |

Key Python rules enforced by Ruff:

- **Google-style docstrings everywhere (`D`)**: Every module, class, method, and function — **including all unit tests in `tests/`** — must have a Google-style docstring (`Args:`, `Returns:`, `Raises:` where applicable). There is **zero `tests/**` exemption** on `D` rules (only `S101` for `assert` is exempted in `tests/**/*.py`, and `D`/`E501` are exempted only in generated `src/*/migrations/*.py`).
- **No `print()` statements (`T20`)**: Use structured operational logging via `logger = logging.getLogger(__name__)` with `extra={...}` context fields. Never leave bare `print()` calls in application or test code.
- **Cryptographic randomness (`S311`)**: Never use Python's `random` module for slugs, share links, job tokens, API keys, correlation IDs, or any security-sensitive identifier. Always use Python's `secrets` module (e.g., `secrets.token_urlsafe(...)`, `secrets.token_hex(...)`, `secrets.compare_digest(...)`).
- **Background tasks (`django.tasks`)**: Test task code using Django's `ImmediateBackend` / `DummyBackend` and verify that task arguments are JSON-serializable and tasks are safe to retry (idempotent).

### Frontend (TypeScript 7.0, Tailwind CSS v4, Vite 8)

Run these commands from the `frontend/` directory:

| Check | Command | What It Enforces |
| --- | --- | --- |
| **TypeScript strict check** | `npm run typecheck` | `tsc --noEmit` under TypeScript 7.0 strict mode |
| **Unit tests** | `npm run test` | Vitest test suite (`vitest run`) |
| **Production build** | `npm run build` | Vite 8 bundle compilation and `src/static_build/.vite/manifest.json` generation |
| **Dependency audit** | `npm audit --audit-level=high` | No high or critical npm vulnerabilities |

## Strict Django 6.0 Content Security Policy (CSP) Rules

This application enforces a strict nonce-based CSP via Django 6.0's `ContentSecurityPolicyMiddleware` and `csp_nonce` (`src/config/settings/base.py`), with **no `unsafe-inline`** and **no `unsafe-eval`**.

### Django Templates (`src/templates/`)

- **Zero inline executable `<script>` blocks** without Django's `nonce="{{ csp_nonce }}"` — prefer external bundled TypeScript modules loaded via Vite tags, and pass structured data using `<script type="application/json" id="...">` (`json_script`).
- **Zero inline `style="..."` attributes** on HTML elements. Use Tailwind CSS v4 utility classes or stylesheet classes in `frontend/src/styles/`.
- **Zero inline `on*=` event handler attributes** (e.g., `onclick=`, `onchange=`, `onsubmit=`). Attach all listeners via `addEventListener` in TypeScript modules.

### TypeScript (`frontend/src/`)

- **Zero `.style.` property mutations** (e.g., `el.style.display = ...`, `el.style.color = ...`). Toggle CSS classes (`classList.toggle(...)`) or `data-*` attributes styled in CSS instead.
- **Zero `.innerHTML` / `.outerHTML` / `insertAdjacentHTML`** assignments. Construct DOM nodes safely with `document.createElement`, `textContent`, `setAttribute`, and `replaceChildren`.
- **Zero `eval()` or `new Function()`** calls.

## Django Migration Guidelines

- **Explicit index names (`<= 30` characters)**: Always specify an explicit `name` on `models.Index(...)` and `models.UniqueConstraint(...)`, and keep every index name **30 characters or fewer** (e.g., `apikey_user_revoked_idx`) to satisfy Django's cross-database identifier check.
- **Test against PostgreSQL**: Always generate and run migrations against a real PostgreSQL 17 database (`uv run python src/manage.py makemigrations` followed by `uv run python src/manage.py migrate --noinput`), not just SQLite.
- **Reversibility**: Keep schema and data migrations reversible whenever practical (`RunPython(forward, reverse_code=backward)`).
- **Avoid manual edits to applied migrations**: Create a new migration instead of editing one already merged to `main`.

## Container Verification

If your changes affect dependencies (`pyproject.toml`, `frontend/package.json`), settings, or static assets, verify that the multi-stage Docker image builds and passes the non-root and deploy checks:

```bash
docker buildx build --load --target runtime -t sudoku-solver:local .
docker run --rm sudoku-solver:local id -u   # Must output 10001
```
