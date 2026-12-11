"""Tests for SolveAttempt, SavedPuzzle, daily challenge tasks, and management command."""

from __future__ import annotations

import datetime
import importlib
import io
import logging
import secrets
from typing import Any

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, migrations, models, transaction
from django.tasks import TaskResultStatus, task_backends
from django.tasks.backends.dummy import DummyBackend
from django.test import override_settings

from puzzles.admin import SavedPuzzleAdmin, SolveAttemptAdmin
from puzzles.models import DailyChallenge, Puzzle, SavedPuzzle, SolveAttempt
from puzzles.services.solver_service import get_cached_solution, grid_to_string
from puzzles.tasks import generate_daily_challenges_task, send_account_email_task
from sudoku_engine.generator import GeneratedPuzzle
from sudoku_engine.models import DifficultyReport, DifficultyTier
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


@pytest.mark.django_db
def test_solve_attempt_and_saved_puzzle_constraints_and_cascades() -> None:
    """SolveAttempt preserves rows on user delete and SavedPuzzle enforces unique (user, puzzle)."""
    user_model = get_user_model()
    user = user_model.objects.create_user(username="attempt_player")

    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()

    challenge = DailyChallenge.objects.create(
        challenge_date=datetime.date(2026, 12, 11),
        variant=Puzzle.Variant.CLASSIC,
        puzzle=puzzle,
    )

    attempt = SolveAttempt.objects.create(
        puzzle=puzzle,
        user=user,
        daily_challenge=challenge,
        session_token=secrets.token_urlsafe(12),
        elapsed_seconds=95,
        hints_used=1,
        mistakes_count=2,
    )
    assert str(attempt) == f"attempt:{puzzle.pk} (95s)"

    saved = SavedPuzzle.objects.create(user=user, puzzle=puzzle, title="Daily Favorite")
    assert str(saved) == "Daily Favorite"

    with pytest.raises(IntegrityError), transaction.atomic():
        SavedPuzzle.objects.create(user=user, puzzle=puzzle, title="Duplicate")

    # Deleting user sets SolveAttempt.user to None and cascades SavedPuzzle.
    user.delete()
    attempt.refresh_from_db()
    assert attempt.user is None
    assert not SavedPuzzle.objects.filter(pk=saved.pk).exists()


def test_migration_0002_and_admin_registrations() -> None:
    """Migration 0002 declares SolveAttempt/SavedPuzzle indexes/constraints and admin registers."""
    assert admin.site.is_registered(SolveAttempt)
    assert admin.site.is_registered(SavedPuzzle)
    assert isinstance(admin.site._registry[SolveAttempt], SolveAttemptAdmin)
    assert isinstance(admin.site._registry[SavedPuzzle], SavedPuzzleAdmin)

    attempt_index_names = {idx.name for idx in SolveAttempt._meta.indexes}
    assert "solveattempt_user_completed_idx" in attempt_index_names

    saved_constraint_names = {c.name for c in SavedPuzzle._meta.constraints}
    assert "unique_saved_puzzle_per_user" in saved_constraint_names

    mig = importlib.import_module("puzzles.migrations.0002_solveattempt_savedpuzzle")
    operations = mig.Migration.operations

    created_models = {op.name for op in operations if isinstance(op, migrations.CreateModel)}
    assert {"SolveAttempt", "SavedPuzzle"} <= created_models

    added_index_names = {op.index.name for op in operations if isinstance(op, migrations.AddIndex)}
    assert "solveattempt_user_completed_idx" in added_index_names

    added_constraints = [
        op.constraint for op in operations if isinstance(op, migrations.AddConstraint)
    ]
    assert any(
        isinstance(c, models.UniqueConstraint) and c.name == "unique_saved_puzzle_per_user"
        for c in added_constraints
    )


@pytest.mark.django_db
def test_generate_daily_challenges_task_uses_pool_warms_cache_and_is_idempotent(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """generate_daily_challenges_task pulls unused pool puzzles, warms cache, and skips existing."""
    cache.clear()

    classic_pool = Puzzle.from_domain_puzzle(CLASSIC_EASY, is_pool_puzzle=True)
    classic_pool.solution = grid_to_string(CLASSIC_EASY_SOLUTION)
    classic_pool.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    classic_pool.difficulty_tier = Puzzle.DifficultyTier.EASY
    classic_pool.difficulty_score = 15
    classic_pool.save()

    killer_pool = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS, is_pool_puzzle=True)
    killer_pool.solution = grid_to_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)
    killer_pool.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    killer_pool.difficulty_tier = Puzzle.DifficultyTier.EASY
    killer_pool.difficulty_score = 20
    killer_pool.save()

    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        first = generate_daily_challenges_task.enqueue(
            days_ahead=1,
            start_date_iso="2026-12-20",
        )

    assert first.status == TaskResultStatus.SUCCESSFUL
    assert first.return_value == {
        "created": 2,
        "skipped": 0,
        "days_ahead": 1,
        "start_date": "2026-12-20",
    }

    classic_dc = DailyChallenge.objects.get(
        challenge_date=datetime.date(2026, 12, 20),
        variant=Puzzle.Variant.CLASSIC,
    )
    killer_dc = DailyChallenge.objects.get(
        challenge_date=datetime.date(2026, 12, 20),
        variant=Puzzle.Variant.KILLER,
    )
    assert classic_dc.puzzle_id == classic_pool.pk
    assert killer_dc.puzzle_id == killer_pool.pk

    assert get_cached_solution(classic_pool.canonical_hash) is not None
    assert get_cached_solution(killer_pool.canonical_hash) is not None

    # Second run is 100% idempotent.
    second = generate_daily_challenges_task.enqueue(
        days_ahead=1,
        start_date_iso="2026-12-20",
    )
    assert second.status == TaskResultStatus.SUCCESSFUL
    assert second.return_value == {
        "created": 0,
        "skipped": 2,
        "days_ahead": 1,
        "start_date": "2026-12-20",
    }


@pytest.mark.django_db
def test_generate_daily_challenges_task_generates_when_pool_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """generate_daily_challenges_task falls back to generating puzzles when pool is empty."""
    cache.clear()
    report = DifficultyReport(
        tier=DifficultyTier.EASY,
        score=18,
        technique_counts={},
        required_backtracking=False,
        elapsed_ms=1.0,
    )
    classic_iter = iter(
        [
            GeneratedPuzzle(puzzle=CLASSIC_EASY, solution=CLASSIC_EASY_SOLUTION, report=report),
            GeneratedPuzzle(puzzle=CLASSIC_MEDIUM, solution=CLASSIC_MEDIUM_SOLUTION, report=report),
        ]
    )
    killer_iter = iter(
        [
            GeneratedPuzzle(
                puzzle=KILLER_EASY_ZERO_GIVENS,
                solution=KILLER_EASY_ZERO_GIVENS_SOLUTION,
                report=report,
            ),
        ]
    )

    monkeypatch.setattr(
        "puzzles.tasks.generate_classic_puzzle",
        lambda *args, **kwargs: next(classic_iter),
    )
    monkeypatch.setattr(
        "puzzles.tasks.generate_killer_puzzle",
        lambda *args, **kwargs: next(killer_iter),
    )

    result = generate_daily_challenges_task.call(days_ahead=1, start_date_iso="2026-12-25")
    assert result == {
        "created": 2,
        "skipped": 0,
        "days_ahead": 1,
        "start_date": "2026-12-25",
    }
    assert DailyChallenge.objects.filter(challenge_date=datetime.date(2026, 12, 25)).count() == 2


def test_generate_daily_challenges_task_validates_arguments() -> None:
    """generate_daily_challenges_task rejects invalid days_ahead and start_date_iso values."""
    with pytest.raises(ValueError, match="days_ahead"):
        generate_daily_challenges_task.call(days_ahead=0)

    with pytest.raises(ValueError, match="days_ahead"):
        generate_daily_challenges_task.call(days_ahead=True)

    with pytest.raises(ValueError, match="Invalid start_date_iso"):
        generate_daily_challenges_task.call(days_ahead=1, start_date_iso="not-a-date")


def test_send_account_email_task_sends_mail_without_logging_pii(
    mailoutbox: list[Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """send_account_email_task sends email, returns domain metadata, and omits PII from logs."""
    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = send_account_email_task.enqueue(
            subject="Password Reset",
            body="Reset link: https://example.test/reset",
            recipient_email="private.user@Example.ORG",
        )

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value == {
        "status": "sent",
        "recipient_domain": "example.org",
    }
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == "Password Reset"
    assert mailoutbox[0].to == ["private.user@Example.ORG"]
    assert all("private.user" not in rec.getMessage() for rec in caplog.records)

    with pytest.raises(ValueError, match="subject"):
        send_account_email_task.call(subject="   ", body="ok", recipient_email="a@b.com")
    with pytest.raises(ValueError, match="body"):
        send_account_email_task.call(subject="ok", body="", recipient_email="a@b.com")
    with pytest.raises(ValueError, match="recipient_email"):
        send_account_email_task.call(subject="ok", body="ok", recipient_email="")


@pytest.mark.django_db
def test_management_command_sync_and_enqueue_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """generate_daily_challenges command supports --sync, default enqueue, and CLI validation."""
    report = DifficultyReport(
        tier=DifficultyTier.EASY,
        score=18,
        technique_counts={},
        required_backtracking=False,
        elapsed_ms=1.0,
    )
    monkeypatch.setattr(
        "puzzles.tasks.generate_classic_puzzle",
        lambda *args, **kwargs: GeneratedPuzzle(
            puzzle=CLASSIC_EASY,
            solution=CLASSIC_EASY_SOLUTION,
            report=report,
        ),
    )
    monkeypatch.setattr(
        "puzzles.tasks.generate_killer_puzzle",
        lambda *args, **kwargs: GeneratedPuzzle(
            puzzle=KILLER_EASY_ZERO_GIVENS,
            solution=KILLER_EASY_ZERO_GIVENS_SOLUTION,
            report=report,
        ),
    )

    out_sync = io.StringIO()
    call_command(
        "generate_daily_challenges",
        "--days-ahead",
        "1",
        "--start-date",
        "2026-12-28",
        "--sync",
        stdout=out_sync,
    )
    assert "created=2" in out_sync.getvalue()
    assert DailyChallenge.objects.filter(challenge_date=datetime.date(2026, 12, 28)).count() == 2

    with override_settings(TASKS=_DUMMY_TASKS_SETTING):
        backend = task_backends["default"]
        assert isinstance(backend, DummyBackend)
        backend.clear()

        out_enqueue = io.StringIO()
        call_command(
            "generate_daily_challenges",
            "--days-ahead",
            "3",
            "--start-date",
            "2026-12-29",
            stdout=out_enqueue,
        )
        assert "Enqueued daily challenge generation task" in out_enqueue.getvalue()
        assert len(backend.results) == 1
        assert backend.results[0].task.queue_name == "generator"
        assert backend.results[0].kwargs == {
            "days_ahead": 3,
            "start_date_iso": "2026-12-29",
        }
        backend.clear()

    with pytest.raises(CommandError, match="days-ahead"):
        call_command("generate_daily_challenges", "--days-ahead", "0")

    with pytest.raises(CommandError, match="Invalid --start-date"):
        call_command("generate_daily_challenges", "--start-date", "2026/99/99")
