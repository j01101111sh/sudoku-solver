"""Service layer package for Sudoku puzzle caching, deduplication, and dispatch."""

from __future__ import annotations

from puzzles.services.solver_service import (
    CACHE_KEY_VERSION,
    DEFAULT_SOLVE_CACHE_TTL_SECONDS,
    DEFAULT_SYNC_BUDGET_SECONDS,
    CachedSolvePayload,
    SolveDispatchResult,
    apply_solve_outcome_to_puzzle,
    build_solve_cache_key,
    get_cached_solution,
    get_or_create_puzzle,
    grid_to_string,
    serialize_solve_steps,
    set_cached_solution,
    solve_or_enqueue,
)

__all__ = [
    "CACHE_KEY_VERSION",
    "DEFAULT_SOLVE_CACHE_TTL_SECONDS",
    "DEFAULT_SYNC_BUDGET_SECONDS",
    "CachedSolvePayload",
    "SolveDispatchResult",
    "apply_solve_outcome_to_puzzle",
    "build_solve_cache_key",
    "get_cached_solution",
    "get_or_create_puzzle",
    "grid_to_string",
    "serialize_solve_steps",
    "set_cached_solution",
    "solve_or_enqueue",
]
