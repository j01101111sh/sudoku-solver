"""Unit tests for Django 6.0 background tasks, backends, queues, and on_commit."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from django.core.cache import cache
from django.db import transaction
from django.tasks import TaskResultStatus, task_backends
from django.tasks.backends.dummy import DummyBackend
from django.tasks.exceptions import InvalidTask
from django.test import override_settings

from puzzles.models import Puzzle, SolveJob
from puzzles.services.solver_service import get_cached_solution, grid_to_string
from puzzles.tasks import (
    enqueue_on_commit,
    generate_token,
    ping_worker,
    replenish_puzzle_pool_task,
    solve_puzzle_task,
)
from sudoku_engine.generator import GeneratedPuzzle
from sudoku_engine.models import (
    DifficultyReport,
    DifficultyTier,
    SolveResult,
    SolverTelemetry,
    SolveStatus,
)
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    CLASSIC_MEDIUM,
    CLASSIC_MEDIUM_SOLUTION,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
)

_DUMMY_TASKS_SETTING = {
    "default": {
        "BACKEND": "django.tasks.backends.dummy.DummyBackend",
        "QUEUES": ["default", "solver", "generator"],
    },
}


def test_ping_worker_executes_with_immediate_backend(caplog: pytest.LogCaptureFixture) -> None:
    """Verify ping_worker executes immediately under ImmediateBackend and logs metrics."""
    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = ping_worker.enqueue(correlation_id="corr-immediate-1")

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value == {
        "status": "pong",
        "correlation_id": "corr-immediate-1",
        "queue": "default",
    }
    assert any("Executed ping_worker diagnostic task" in rec.message for rec in caplog.records)


@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_ping_worker_records_in_dummy_backend() -> None:
    """Verify DummyBackend captures enqueued tasks without executing them."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    result = ping_worker.enqueue(correlation_id="corr-dummy-1")
    assert result.status == TaskResultStatus.READY
    assert len(backend.results) == 1
    assert backend.results[0].id == result.id

    backend.clear()
    assert backend.results == []


@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_named_queues_and_invalid_queue_validation() -> None:
    """Verify allowed named queues succeed and unknown queues raise InvalidTask."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    solver_result = ping_worker.using(queue_name="solver").enqueue("corr-solver")
    generator_result = ping_worker.using(queue_name="generator").enqueue("corr-generator")
    assert solver_result.task.queue_name == "solver"
    assert generator_result.task.queue_name == "generator"
    assert len(backend.results) == 2

    with pytest.raises(InvalidTask):
        ping_worker.using(queue_name="nonexistent").enqueue("corr-invalid")

    backend.clear()


@pytest.mark.django_db(transaction=True)
@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_enqueue_on_commit_respects_transaction_boundaries() -> None:
    """Verify enqueue_on_commit dispatches only when the surrounding DB transaction commits."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    with transaction.atomic():
        enqueue_on_commit(ping_worker, correlation_id="corr-committed")
        assert len(backend.results) == 0

    assert len(backend.results) == 1
    assert backend.results[0].kwargs == {"correlation_id": "corr-committed"}

    backend.clear()

    with pytest.raises(RuntimeError, match="force rollback"), transaction.atomic():
        enqueue_on_commit(ping_worker, correlation_id="corr-rolled-back")
        msg = "force rollback"
        raise RuntimeError(msg)

    assert backend.results == []


def test_generate_token_returns_unique_tokens_and_validates_length() -> None:
    """Verify generate_token uses cryptographic entropy and rejects non-positive sizes."""
    first = generate_token(16)
    second = generate_token(16)
    assert first != second
    assert len(first) >= 16

    with pytest.raises(ValueError, match="positive integer"):
        generate_token(0)


@pytest.mark.django_db
def test_solve_puzzle_task_classic_lifecycle_and_steps(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify solve_puzzle_task transitions Classic STEPS jobs and persists steps and grade."""
    cache.clear()
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.STEPS)
    assert job.pk is not None
    assert job.status == SolveJob.Status.PENDING

    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = solve_puzzle_task.enqueue(solve_job_id=job.pk)

    assert result.status == TaskResultStatus.SUCCESSFUL
    summary = result.return_value
    assert summary["solve_job_id"] == job.pk
    assert summary["status"] == SolveJob.Status.SUCCEEDED
    assert summary["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert isinstance(summary["duration_ms"], float)

    job.refresh_from_db()
    puzzle.refresh_from_db()

    assert job.status == SolveJob.Status.SUCCEEDED
    assert job.started_at is not None
    assert job.finished_at is not None
    assert job.duration_ms is not None
    assert job.duration_ms >= 0.0
    assert job.error_message == ""

    assert puzzle.solution == grid_to_string(CLASSIC_EASY_SOLUTION)
    assert puzzle.solution_status == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert puzzle.difficulty_tier is not None
    assert puzzle.difficulty_score is not None
    assert len(puzzle.steps_json) > 0
    assert any("Completed SolveJob" in rec.message for rec in caplog.records)


@pytest.mark.django_db
def test_solve_puzzle_task_killer_lifecycle() -> None:
    """Verify solve_puzzle_task solves and persists a Killer Sudoku puzzle job."""
    cache.clear()
    puzzle = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.SOLVE)
    assert job.pk is not None

    result = solve_puzzle_task.enqueue(solve_job_id=job.pk)

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value["status"] == SolveJob.Status.SUCCEEDED
    assert result.return_value["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE

    job.refresh_from_db()
    puzzle.refresh_from_db()

    assert job.status == SolveJob.Status.SUCCEEDED
    assert job.started_at is not None
    assert job.finished_at is not None
    assert puzzle.solution == grid_to_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)
    assert puzzle.solution_status == Puzzle.SolutionStatus.SOLVED_UNIQUE


@pytest.mark.django_db
@pytest.mark.parametrize(
    "terminal_status",
    [SolveJob.Status.SUCCEEDED, SolveJob.Status.TIMEOUT],
)
def test_solve_puzzle_task_idempotent_for_terminal_jobs(
    terminal_status: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify re-running solve_puzzle_task on a terminal job skips without re-solving."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, status=terminal_status)
    assert job.pk is not None

    def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
        msg = "solve_puzzle must not be invoked for already-terminal jobs"
        raise AssertionError(msg)

    monkeypatch.setattr("puzzles.tasks.solve_puzzle", _fail_if_called)

    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = solve_puzzle_task.enqueue(solve_job_id=job.pk)

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value == {
        "status": terminal_status,
        "solve_job_id": job.pk,
        "skipped": True,
    }
    assert any("Skipping already-terminal SolveJob" in rec.message for rec in caplog.records)


@pytest.mark.django_db
def test_solve_puzzle_task_handles_timeout(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify SolveStatus.TIMEOUT updates job and pending puzzle status and logs WARNING."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.SOLVE)
    assert job.pk is not None

    def _fake_timeout(*args: Any, **kwargs: Any) -> SolveResult:
        return SolveResult(
            status=SolveStatus.TIMEOUT,
            solutions=(),
            telemetry=SolverTelemetry(
                elapsed_ms=15000.0,
                nodes_explored=500,
                backtracks=250,
                propagation_steps=1000,
            ),
        )

    monkeypatch.setattr("puzzles.tasks.solve_puzzle", _fake_timeout)

    with caplog.at_level(logging.WARNING, logger="puzzles.tasks"):
        result = solve_puzzle_task.enqueue(solve_job_id=job.pk)

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value["status"] == SolveJob.Status.TIMEOUT
    assert result.return_value["solution_status"] == Puzzle.SolutionStatus.TIMEOUT

    job.refresh_from_db()
    puzzle.refresh_from_db()

    assert job.status == SolveJob.Status.TIMEOUT
    assert job.error_message == "Solver exceeded time budget."
    assert job.finished_at is not None
    assert job.duration_ms is not None
    assert puzzle.solution_status == Puzzle.SolutionStatus.TIMEOUT
    assert any(rec.levelno == logging.WARNING for rec in caplog.records)


@pytest.mark.django_db
def test_solve_puzzle_task_handles_unexpected_exception(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify unexpected exceptions mark the job FAILED, store error text, and log exception."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.SOLVE)
    assert job.pk is not None

    def _raise_error(*args: Any, **kwargs: Any) -> Any:
        msg = "simulated solver crash"
        raise RuntimeError(msg)

    monkeypatch.setattr("puzzles.tasks.solve_puzzle", _raise_error)

    with caplog.at_level(logging.ERROR, logger="puzzles.tasks"):
        result = solve_puzzle_task.enqueue(solve_job_id=job.pk)

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value["status"] == SolveJob.Status.FAILED

    job.refresh_from_db()
    assert job.status == SolveJob.Status.FAILED
    assert "simulated solver crash" in job.error_message
    assert job.finished_at is not None
    assert job.duration_ms is not None
    assert any(rec.levelno == logging.ERROR for rec in caplog.records)


@pytest.mark.django_db
def test_solve_puzzle_task_handles_missing_job_id(caplog: pytest.LogCaptureFixture) -> None:
    """Verify missing solve_job_id logs WARNING and returns missing status."""
    missing_id = 999_999_999
    with caplog.at_level(logging.WARNING, logger="puzzles.tasks"):
        result = solve_puzzle_task.enqueue(solve_job_id=missing_id)

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value == {"status": "missing", "solve_job_id": missing_id}
    assert any(rec.levelno == logging.WARNING for rec in caplog.records)


@pytest.mark.django_db
def test_replenish_puzzle_pool_task_classic_and_already_stocked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify replenish_puzzle_pool_task stocks Classic pool, warms cache, and skips when full."""
    cache.clear()
    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        first = replenish_puzzle_pool_task.enqueue(
            variant="classic",
            difficulty="easy",
            target_count=2,
        )

    assert first.status == TaskResultStatus.SUCCESSFUL
    assert first.return_value["variant"] == "classic"
    assert first.return_value["difficulty"] == "easy"
    assert first.return_value["created"] == 2
    assert first.return_value["total"] == 2
    assert first.return_value["target"] == 2
    assert isinstance(first.return_value["duration_ms"], float)

    pool_puzzles = list(
        Puzzle.objects.filter(
            variant=Puzzle.Variant.CLASSIC,
            difficulty_tier=Puzzle.DifficultyTier.EASY,
            is_pool_puzzle=True,
        )
    )
    assert len(pool_puzzles) == 2
    assert len({p.canonical_hash for p in pool_puzzles}) == 2
    for puzzle in pool_puzzles:
        assert puzzle.solution_status == Puzzle.SolutionStatus.SOLVED_UNIQUE
        assert puzzle.solution is not None
        assert len(puzzle.solution) == 81
        assert puzzle.difficulty_score is not None
        cached = get_cached_solution(puzzle.canonical_hash)
        assert cached is not None
        assert cached.solution == puzzle.solution

    second = replenish_puzzle_pool_task.enqueue(
        variant="classic",
        difficulty="easy",
        target_count=2,
    )
    assert second.status == TaskResultStatus.SUCCESSFUL
    assert second.return_value == {
        "variant": "classic",
        "difficulty": "easy",
        "created": 0,
        "total": 2,
        "target": 2,
    }


@pytest.mark.django_db
def test_replenish_puzzle_pool_task_deduplicates_by_canonical_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify duplicate generated canonical hashes are skipped without creating duplicate rows."""
    cache.clear()
    report = DifficultyReport(
        tier=DifficultyTier.EASY,
        score=20,
        technique_counts={},
        required_backtracking=False,
        elapsed_ms=1.0,
    )
    generated_sequence = iter(
        [
            GeneratedPuzzle(puzzle=CLASSIC_EASY, solution=CLASSIC_EASY_SOLUTION, report=report),
            GeneratedPuzzle(puzzle=CLASSIC_EASY, solution=CLASSIC_EASY_SOLUTION, report=report),
            GeneratedPuzzle(puzzle=CLASSIC_MEDIUM, solution=CLASSIC_MEDIUM_SOLUTION, report=report),
        ]
    )

    def _fake_generate(*args: Any, **kwargs: Any) -> GeneratedPuzzle:
        return next(generated_sequence)

    monkeypatch.setattr("puzzles.tasks.generate_classic_puzzle", _fake_generate)

    result = replenish_puzzle_pool_task.enqueue(
        variant="classic",
        difficulty="easy",
        target_count=2,
    )

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value["created"] == 2
    assert result.return_value["total"] == 2

    hashes = list(
        Puzzle.objects.filter(
            variant=Puzzle.Variant.CLASSIC,
            difficulty_tier=Puzzle.DifficultyTier.EASY,
            is_pool_puzzle=True,
        ).values_list("canonical_hash", flat=True)
    )
    assert len(hashes) == 2
    assert set(hashes) == {CLASSIC_EASY.canonical_hash(), CLASSIC_MEDIUM.canonical_hash()}


@pytest.mark.django_db
def test_replenish_puzzle_pool_task_killer_pool() -> None:
    """Verify replenish_puzzle_pool_task generates unique Killer pool puzzles and warms cache."""
    cache.clear()
    result = replenish_puzzle_pool_task.enqueue(
        variant="killer",
        difficulty="easy",
        target_count=1,
    )

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value["variant"] == "killer"
    assert result.return_value["difficulty"] == "easy"
    assert result.return_value["created"] == 1
    assert result.return_value["total"] == 1

    killer_puzzle = Puzzle.objects.get(
        variant=Puzzle.Variant.KILLER,
        difficulty_tier=Puzzle.DifficultyTier.EASY,
        is_pool_puzzle=True,
    )
    assert killer_puzzle.solution_status == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert killer_puzzle.solution is not None
    assert len(killer_puzzle.solution) == 81
    assert len(killer_puzzle.cages_json) > 0
    cached = get_cached_solution(killer_puzzle.canonical_hash)
    assert cached is not None
    assert cached.solution == killer_puzzle.solution


def test_replenish_puzzle_pool_task_validates_arguments() -> None:
    """Verify replenish_puzzle_pool_task rejects invalid variant, difficulty, and target_count."""
    with pytest.raises(ValueError, match="Unsupported puzzle variant"):
        replenish_puzzle_pool_task.call(variant="hyper", difficulty="easy", target_count=1)

    with pytest.raises(ValueError, match="Unsupported difficulty tier"):
        replenish_puzzle_pool_task.call(variant="classic", difficulty="impossible", target_count=1)

    with pytest.raises(ValueError, match="non-negative integer"):
        replenish_puzzle_pool_task.call(variant="classic", difficulty="easy", target_count=-1)

    with pytest.raises(ValueError, match="non-negative integer"):
        replenish_puzzle_pool_task.call(variant="classic", difficulty="easy", target_count=True)


@pytest.mark.django_db(transaction=True)
@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_enqueue_on_commit_solve_puzzle_task_commit_and_rollback() -> None:
    """Verify enqueue_on_commit(solve_puzzle_task, ...) respects DB commit and rollback."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()

    with transaction.atomic():
        job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.SOLVE)
        assert job.pk is not None
        enqueue_on_commit(solve_puzzle_task, solve_job_id=job.pk)
        assert len(backend.results) == 0

    assert len(backend.results) == 1
    assert backend.results[0].task.queue_name == "solver"
    assert backend.results[0].kwargs == {"solve_job_id": job.pk}

    backend.clear()

    with pytest.raises(RuntimeError, match="abort solve"), transaction.atomic():
        rolled_back_job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.STEPS)
        assert rolled_back_job.pk is not None
        enqueue_on_commit(solve_puzzle_task, solve_job_id=rolled_back_job.pk)
        msg = "abort solve"
        raise RuntimeError(msg)

    assert backend.results == []
