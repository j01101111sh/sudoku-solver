# ADR-001: Pure-Python Solver Engine Decoupled from Django

- **Status**: Accepted
- **Date**: 2026-12-12
- **Deciders**: Core Architecture Team

## Context

The Sudoku & Killer Sudoku Solver platform serves multiple execution contexts:

1. Interactive web requests and asynchronous RQ workers inside the Django 6.0 application (`src/puzzles/`, `src/api/`).
2. A standalone command-line tool (`sudoku-solve`) for batch solving, validation, hint generation, Killer cage combination lookup, and puzzle generation.
3. High-frequency unit tests, property tests, and worst-case adversarial stress benchmarks.

Coupling algorithmic solver code to Django ORM models, settings, or HTTP request lifecycles slows down unit tests, complicates profiling and optimization, prevents standalone CLI usage without configuring `DJANGO_SETTINGS_MODULE`, and risks leaking web-layer concerns into core mathematical logic.

## Decision

Implement the entire Sudoku domain model, validation, exact bitmask solver, 17-technique human-style logical solver, 5-tier difficulty grader, composable variant constraints (`Diagonal`, `Anti-Knight`, `Anti-King`), puzzle generator, I/O parsers, and CLI as a **zero-Django, pure-Python package** under `src/sudoku_engine/`.

Key architectural boundaries:

- **Zero framework imports**: `src/sudoku_engine/` imports only the Python 3.14 standard library. It has no dependency on `django`, `psycopg`, `redis`, or `rq`.
- **Immutable value objects**: Domain types (`CellCoord`, `KillerCage`, `SudokuPuzzle`, `SolveResult`, `SolveStep`, `DifficultyReport`, `SolverTelemetry`) are `@dataclass(frozen=True, slots=True)` structures with strict validation and deterministic `canonical_hash()` SHA-256 fingerprinting.
- **Explicit adapter boundary**: Django models (`puzzles.models.Puzzle`) convert to and from the domain layer via `Puzzle.to_domain_puzzle()` and `Puzzle.from_domain_puzzle()`. All web views, REST endpoints, and background tasks call pure functions (`solve_puzzle`, `solve_logically`, `get_next_hint`, `grade_puzzle`, `generate_classic_puzzle`, `generate_killer_puzzle`, `validate_puzzle`) with explicit wall-clock `timeout_seconds` budgets.
- **Standalone CLI entrypoint**: `pyproject.toml` exposes `sudoku-solve = "sudoku_engine.cli:main"` directly from the pure-Python package.

## Alternatives Considered

### 1. Embed solver logic directly inside Django app services (`puzzles/solver.py`)
- **Pros**: Fewer translation layers between ORM models and solver data structures.
- **Cons**: Requires Django initialization (`django.setup()`) for every solver test and CLI invocation; tight coupling between ORM schema changes and bitmask solver internals; harder to reuse or publish as an independent library.

### 2. Write the solver in Rust/C++ via PyO3 or Cython extensions
- **Pros**: Higher raw throughput for extreme brute-force searches.
- **Cons**: Adds cross-platform wheel compilation, multi-language toolchain complexity in Docker/CI, and harder contributor onboarding. Python 3.14 integer bitmasks with precomputed peer tables, Killer cage combination masks, and MRV heuristics already solve Classic and Killer puzzles in milliseconds while keeping the entire stack in a single language.

## Consequences

### Positive
- Pure-Python solver tests run in milliseconds without touching PostgreSQL, Redis, or Django's test runner.
- `sudoku-solve` works out of the box in any Python 3.14 environment without database or environment configuration.
- Deterministic, side-effect-free functions make caching (by `canonical_hash`), timeout enforcement, and adversarial stress benchmarking straightforward.
- Composable variant constraints (`sudoku_engine.constraints.Constraint`) extend cleanly across validation, exact solving, and logical solving without touching Django models.

### Negative
- Requires explicit serialization/deserialization adapters (`to_domain_puzzle()` / `from_domain_puzzle()`) between `puzzles.models.Puzzle` and `sudoku_engine.models.SudokuPuzzle`.
- Pure-Python backtracking is slower than native C/Rust on pathological near-empty Killer grids, mitigated by bitmask propagation, bounded `timeout_seconds` budgets, and async RQ worker handoff.
