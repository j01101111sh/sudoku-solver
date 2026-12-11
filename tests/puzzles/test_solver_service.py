"""Tests for Redis caching, canonical puzzle deduplication, and solve dispatch."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import override_settings

from puzzles import tasks as puzzles_tasks
from puzzles.models import Puzzle, SolveJob
from puzzles.services import (
    CACHE_KEY_VERSION,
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
    solver_service,
)
from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.logical_solver import solve_logically
from sudoku_engine.models import (
    KillerCage,
    SolveResult,
    SolverTelemetry,
    SolveStatus,
    SudokuPuzzle,
)
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    CLASSIC_MULTI_SOLUTION,
    CLASSIC_UNSOLVABLE,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
)


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after every test."""
    cache.clear()
    yield
    cache.clear()


def _reordered_killer_puzzle(puzzle: SudokuPuzzle) -> SudokuPuzzle:
    """Return an equivalent Killer puzzle with reversed cage and cell ordering."""
    reordered_cages = tuple(
        KillerCage(cells=tuple(reversed(cage.cells)), target_sum=cage.target_sum)
        for cage in reversed(puzzle.cages)
    )
    return replace(puzzle, cages=reordered_cages)


def _zero_telemetry() -> SolverTelemetry:
    """Return a zeroed ``SolverTelemetry`` instance for deterministic test stubs."""
    return SolverTelemetry(
        elapsed_ms=1.0,
        nodes_explored=0,
        backtracks=0,
        propagation_steps=0,
    )


# ---------------------------------------------------------------------------
# Serialization, payload validation, and versioned cache keys
# ---------------------------------------------------------------------------


def test_grid_to_string_and_serialize_solve_steps() -> None:
    """Verify grid serialization and JSON-safe solve step serialization."""
    solution_str = grid_to_string(CLASSIC_EASY_SOLUTION)
    assert len(solution_str) == 81
    assert solution_str.startswith("534678912")

    logical_result = solve_logically(CLASSIC_EASY, allow_fallback=True, timeout_seconds=2.0)
    assert logical_result.solved is True
    serialized = serialize_solve_steps(logical_result.steps)
    assert len(serialized) == len(logical_result.steps)
    assert len(serialized) > 0

    first_step = serialized[0]
    assert isinstance(first_step["technique"], str)
    assert isinstance(first_step["difficulty_weight"], int)
    assert isinstance(first_step["placements"], list)
    assert isinstance(first_step["eliminations"], list)
    assert isinstance(first_step["highlight_cells"], list)
    assert isinstance(first_step["highlight_cages"], list)
    assert isinstance(first_step["explanation"], str)


def test_cached_solve_payload_round_trip_and_malformed_rejection() -> None:
    """Verify CachedSolvePayload serializes cleanly and rejects malformed dicts."""
    payload = CachedSolvePayload(
        canonical_hash="a" * 64,
        solution=grid_to_string(CLASSIC_EASY_SOLUTION),
        second_solution=None,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        difficulty_tier=Puzzle.DifficultyTier.EASY,
        difficulty_score=120,
        steps_json=[{"technique": "naked_single", "explanation": "Single candidate"}],
    )
    raw = payload.to_dict()
    restored = CachedSolvePayload.from_dict(raw)
    assert restored == payload

    assert CachedSolvePayload.from_dict({}) is None
    assert (
        CachedSolvePayload.from_dict({"canonical_hash": "", "solution_status": "solved_unique"})
        is None
    )
    assert (
        CachedSolvePayload.from_dict(
            {
                "canonical_hash": "a" * 64,
                "solution_status": "solved_unique",
                "difficulty_score": True,
            }
        )
        is None
    )
    assert (
        CachedSolvePayload.from_dict(
            {
                "canonical_hash": "a" * 64,
                "solution_status": "solved_unique",
                "steps_json": "not-a-list",
            }
        )
        is None
    )


def test_versioned_cache_key_isolation() -> None:
    """Verify versioned cache keys isolate payloads across schema versions (v1 vs v2)."""
    canonical_hash = CLASSIC_EASY.canonical_hash()
    key_v1 = build_solve_cache_key(canonical_hash, version="v1")
    key_v2 = build_solve_cache_key(canonical_hash, version="v2")

    assert key_v1 == f"puzzle:solve:{CACHE_KEY_VERSION}:{canonical_hash}"
    assert key_v2 == f"puzzle:solve:v2:{canonical_hash}"
    assert key_v1 != key_v2

    payload_v1 = CachedSolvePayload(
        canonical_hash=canonical_hash,
        solution=grid_to_string(CLASSIC_EASY_SOLUTION),
        second_solution=None,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        difficulty_tier=Puzzle.DifficultyTier.EASY,
        difficulty_score=100,
        steps_json=[],
    )
    payload_v2 = CachedSolvePayload(
        canonical_hash=canonical_hash,
        solution=grid_to_string(CLASSIC_EASY_SOLUTION),
        second_solution=None,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        difficulty_tier=Puzzle.DifficultyTier.MEDIUM,
        difficulty_score=550,
        steps_json=[],
    )

    assert set_cached_solution(payload_v1, version="v1") is True
    assert get_cached_solution(canonical_hash, version="v1") == payload_v1
    assert get_cached_solution(canonical_hash, version="v2") is None

    assert set_cached_solution(payload_v2, version="v2") is True
    assert get_cached_solution(canonical_hash, version="v1") == payload_v1
    assert get_cached_solution(canonical_hash, version="v2") == payload_v2


# ---------------------------------------------------------------------------
# Canonical deduplication across equivalent Killer cage orderings
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_equivalent_killer_puzzles_share_canonical_record_and_cache_key() -> None:
    """Equivalent Killer puzzles with reordered cages share one Puzzle row and cache key."""
    reordered = _reordered_killer_puzzle(KILLER_EASY_ZERO_GIVENS)
    assert reordered.cages != KILLER_EASY_ZERO_GIVENS.cages
    assert reordered.canonical_hash() == KILLER_EASY_ZERO_GIVENS.canonical_hash()
    assert build_solve_cache_key(reordered.canonical_hash()) == build_solve_cache_key(
        KILLER_EASY_ZERO_GIVENS.canonical_hash()
    )

    first_dispatch = solve_or_enqueue(KILLER_EASY_ZERO_GIVENS, sync_timeout_seconds=2.0)
    assert first_dispatch.source == "sync"
    assert first_dispatch.cached_payload is not None
    assert first_dispatch.cached_payload.solution == grid_to_string(
        KILLER_EASY_ZERO_GIVENS_SOLUTION
    )
    assert Puzzle.objects.count() == 1

    with patch.object(
        solver_service,
        "solve_puzzle",
        side_effect=AssertionError("solve_puzzle must not be called on canonical cache hit"),
    ):
        second_dispatch = solve_or_enqueue(reordered, sync_timeout_seconds=2.0)

    assert second_dispatch.source == "cache"
    assert second_dispatch.puzzle.pk == first_dispatch.puzzle.pk
    assert second_dispatch.cached_payload == first_dispatch.cached_payload
    assert Puzzle.objects.count() == 1


@pytest.mark.django_db
def test_get_or_create_puzzle_deduplicates_and_validates() -> None:
    """get_or_create_puzzle returns existing canonical row and rejects invalid puzzles."""
    puzzle_one, created_one = get_or_create_puzzle(CLASSIC_EASY)
    puzzle_two, created_two = get_or_create_puzzle(CLASSIC_EASY)

    assert created_one is True
    assert created_two is False
    assert puzzle_one.pk == puzzle_two.pk

    invalid_puzzle = SudokuPuzzle.from_string("55" + "0" * 79)
    with pytest.raises(PuzzleValidationError):
        get_or_create_puzzle(invalid_puzzle)


# ---------------------------------------------------------------------------
# Lookup order: Redis cache -> PostgreSQL -> sync fast-path -> async queue
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_solve_or_enqueue_lookup_order_sync_then_cache_then_database() -> None:
    """Verify full resolution ladder: sync compute -> Redis cache hit -> DB hit warming Redis."""
    expected_solution = grid_to_string(CLASSIC_EASY_SOLUTION)

    # 1. Cold miss: bounded sync compute persists to DB and populates Redis.
    sync_result = solve_or_enqueue(CLASSIC_EASY, sync_timeout_seconds=1.0)
    assert isinstance(sync_result, SolveDispatchResult)
    assert sync_result.source == "sync"
    assert sync_result.solve_job is None
    assert sync_result.cached_payload is not None
    assert sync_result.cached_payload.solution == expected_solution
    assert sync_result.cached_payload.solution_status == Puzzle.SolutionStatus.SOLVED_UNIQUE

    # 2. Warm Redis hit: must return immediately without invoking solve_puzzle.
    with patch.object(
        solver_service,
        "solve_puzzle",
        side_effect=AssertionError("solve_puzzle must not be called on Redis cache hit"),
    ):
        cache_result = solve_or_enqueue(CLASSIC_EASY, sync_timeout_seconds=1.0)
    assert cache_result.source == "cache"
    assert cache_result.solve_job is None
    assert cache_result.puzzle.pk == sync_result.puzzle.pk
    assert cache_result.cached_payload == sync_result.cached_payload

    # 3. Redis miss + PostgreSQL hit: must return from DB and warm Redis without solving.
    cache.clear()
    assert get_cached_solution(CLASSIC_EASY.canonical_hash()) is None

    with patch.object(
        solver_service,
        "solve_puzzle",
        side_effect=AssertionError("solve_puzzle must not be called on database hit"),
    ):
        db_result = solve_or_enqueue(CLASSIC_EASY, sync_timeout_seconds=1.0)
    assert db_result.source == "database"
    assert db_result.solve_job is None
    assert db_result.puzzle.pk == sync_result.puzzle.pk
    assert db_result.cached_payload is not None
    assert db_result.cached_payload.solution == expected_solution

    # Verify Redis cache was warmed by the PostgreSQL hit.
    warmed = get_cached_solution(CLASSIC_EASY.canonical_hash())
    assert warmed == db_result.cached_payload


@pytest.mark.django_db
def test_solve_or_enqueue_steps_mode_upgrades_stepless_record_and_caches() -> None:
    """STEPS mode recomputes logical walkthrough when prior SOLVE record lacked steps."""
    solve_dispatch = solve_or_enqueue(
        CLASSIC_EASY,
        mode=SolveJob.Mode.SOLVE,
        sync_timeout_seconds=1.0,
    )
    assert solve_dispatch.source == "sync"
    assert solve_dispatch.cached_payload is not None
    assert solve_dispatch.cached_payload.steps_json == []

    steps_dispatch = solve_or_enqueue(
        CLASSIC_EASY,
        mode=SolveJob.Mode.STEPS,
        sync_timeout_seconds=1.0,
    )
    assert steps_dispatch.source == "sync"
    assert steps_dispatch.cached_payload is not None
    assert len(steps_dispatch.cached_payload.steps_json) > 0
    assert steps_dispatch.cached_payload.difficulty_tier is not None
    assert steps_dispatch.cached_payload.difficulty_score is not None

    with patch.object(
        solver_service,
        "solve_puzzle",
        side_effect=AssertionError("solve_puzzle must not be called once steps are cached"),
    ):
        cached_steps = solve_or_enqueue(
            CLASSIC_EASY,
            mode=SolveJob.Mode.STEPS,
            sync_timeout_seconds=1.0,
        )
    assert cached_steps.source == "cache"
    assert cached_steps.cached_payload == steps_dispatch.cached_payload


@pytest.mark.django_db
def test_solve_or_enqueue_force_async_creates_job_and_enqueues_on_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """force_async=True skips sync compute and schedules solve_puzzle_task via enqueue_on_commit."""
    enqueued_calls: list[tuple[Any, dict[str, Any]]] = []

    def _fake_enqueue(task_obj: Any, *args: Any, **kwargs: Any) -> None:
        enqueued_calls.append((task_obj, kwargs))

    monkeypatch.setattr(puzzles_tasks, "enqueue_on_commit", _fake_enqueue)

    with patch.object(
        solver_service,
        "solve_puzzle",
        side_effect=AssertionError("solve_puzzle must not run when force_async=True"),
    ):
        dispatch = solve_or_enqueue(
            CLASSIC_EASY,
            mode=SolveJob.Mode.STEPS,
            force_async=True,
        )

    assert dispatch.source == "async"
    assert dispatch.cached_payload is None
    assert dispatch.solve_job is not None
    assert dispatch.solve_job.status == SolveJob.Status.PENDING
    assert dispatch.solve_job.mode == SolveJob.Mode.STEPS
    assert dispatch.solve_job.puzzle_id == dispatch.puzzle.pk
    assert len(enqueued_calls) == 1
    task_obj, kwargs = enqueued_calls[0]
    assert task_obj is puzzles_tasks.solve_puzzle_task
    assert kwargs == {"solve_job_id": dispatch.solve_job.pk}


@pytest.mark.django_db
def test_solve_or_enqueue_sync_timeout_falls_back_to_async_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulated sync TIMEOUT hands off to SolveJob + enqueue_on_commit."""
    enqueued_calls: list[tuple[Any, dict[str, Any]]] = []

    def _fake_enqueue(task_obj: Any, *args: Any, **kwargs: Any) -> None:
        enqueued_calls.append((task_obj, kwargs))

    monkeypatch.setattr(puzzles_tasks, "enqueue_on_commit", _fake_enqueue)

    timeout_result = SolveResult(
        status=SolveStatus.TIMEOUT,
        solutions=(),
        telemetry=_zero_telemetry(),
    )
    with patch.object(solver_service, "solve_puzzle", return_value=timeout_result) as mock_solve:
        dispatch = solve_or_enqueue(
            CLASSIC_EASY,
            mode=SolveJob.Mode.SOLVE,
            sync_timeout_seconds=0.05,
        )

    mock_solve.assert_called_once_with(CLASSIC_EASY, max_solutions=2, timeout_seconds=0.05)
    assert dispatch.source == "async"
    assert dispatch.cached_payload is None
    assert dispatch.solve_job is not None
    assert dispatch.solve_job.status == SolveJob.Status.PENDING
    assert len(enqueued_calls) == 1
    assert enqueued_calls[0] == (
        puzzles_tasks.solve_puzzle_task,
        {"solve_job_id": dispatch.solve_job.pk},
    )


@pytest.mark.django_db
def test_apply_solve_outcome_handles_multiple_and_unsolvable_puzzles() -> None:
    """Multiple-solution and unsolvable puzzles persist accurate status and solution fields."""
    multi_dispatch = solve_or_enqueue(CLASSIC_MULTI_SOLUTION, sync_timeout_seconds=1.0)
    assert multi_dispatch.source == "sync"
    assert multi_dispatch.cached_payload is not None
    assert multi_dispatch.cached_payload.solution_status == Puzzle.SolutionStatus.SOLVED_MULTIPLE
    assert multi_dispatch.cached_payload.solution is not None
    assert multi_dispatch.cached_payload.second_solution is not None
    assert multi_dispatch.cached_payload.solution != multi_dispatch.cached_payload.second_solution

    unsolvable_dispatch = solve_or_enqueue(CLASSIC_UNSOLVABLE, sync_timeout_seconds=1.0)
    assert unsolvable_dispatch.source == "sync"
    assert unsolvable_dispatch.cached_payload is not None
    assert unsolvable_dispatch.cached_payload.solution_status == Puzzle.SolutionStatus.UNSOLVABLE
    assert unsolvable_dispatch.cached_payload.solution is None
    assert unsolvable_dispatch.cached_payload.second_solution is None


@pytest.mark.django_db
def test_apply_solve_outcome_does_not_cache_timeout_status() -> None:
    """Timeout outcomes persist status on the Puzzle without poisoning Redis cache."""
    puzzle, _ = get_or_create_puzzle(CLASSIC_EASY)
    timeout_result = SolveResult(
        status=SolveStatus.TIMEOUT,
        solutions=(),
        telemetry=_zero_telemetry(),
    )
    payload = apply_solve_outcome_to_puzzle(puzzle, solve_result=timeout_result)
    assert payload.solution_status == Puzzle.SolutionStatus.TIMEOUT
    assert get_cached_solution(puzzle.canonical_hash) is None


# ---------------------------------------------------------------------------
# Graceful Redis outage degradation & settings overrides
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_redis_outage_degrades_gracefully_with_structured_warning_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Simulated Redis ConnectionError on get/set degrades to DB + compute with WARNING logs."""
    caplog.set_level(logging.WARNING, logger=solver_service.logger.name)

    with (
        patch.object(solver_service.cache, "get", side_effect=ConnectionError("redis down")),
        patch.object(solver_service.cache, "set", side_effect=ConnectionError("redis down")),
    ):
        first_dispatch = solve_or_enqueue(CLASSIC_EASY, sync_timeout_seconds=1.0)
        second_dispatch = solve_or_enqueue(CLASSIC_EASY, sync_timeout_seconds=1.0)

    assert first_dispatch.source == "sync"
    assert first_dispatch.cached_payload is not None
    assert first_dispatch.cached_payload.solution == grid_to_string(CLASSIC_EASY_SOLUTION)

    # On the second call, Redis read still fails so resolution degrades cleanly to PostgreSQL.
    assert second_dispatch.source == "database"
    assert second_dispatch.cached_payload is not None
    assert second_dispatch.cached_payload.solution == grid_to_string(CLASSIC_EASY_SOLUTION)

    warning_events = [
        getattr(record, "event", None)
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]
    assert "solve_cache_read_error" in warning_events
    assert "solve_cache_write_error" in warning_events


@override_settings(SOLVE_CACHE_TTL_SECONDS=900, SOLVER_SYNC_BUDGET_SECONDS=0.25)
@pytest.mark.django_db
def test_settings_overrides_control_cache_ttl_and_sync_budget() -> None:
    """SOLVE_CACHE_TTL_SECONDS and SOLVER_SYNC_BUDGET_SECONDS settings override defaults."""
    payload = CachedSolvePayload(
        canonical_hash=CLASSIC_EASY.canonical_hash(),
        solution=grid_to_string(CLASSIC_EASY_SOLUTION),
        second_solution=None,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        difficulty_tier=None,
        difficulty_score=None,
        steps_json=[],
    )

    mock_set = MagicMock()
    with patch.object(solver_service.cache, "set", mock_set):
        assert set_cached_solution(payload) is True
    mock_set.assert_called_once()
    assert mock_set.call_args.kwargs["timeout"] == 900

    observed_budgets: list[float] = []
    real_solve = solver_service.solve_puzzle

    def _spy_solve(puzzle: SudokuPuzzle, **kwargs: Any) -> SolveResult:
        observed_budgets.append(float(kwargs["timeout_seconds"]))
        return real_solve(puzzle, **kwargs)

    with patch.object(solver_service, "solve_puzzle", side_effect=_spy_solve):
        dispatch = solve_or_enqueue(CLASSIC_EASY)

    assert dispatch.source == "sync"
    assert observed_budgets == [0.25]
