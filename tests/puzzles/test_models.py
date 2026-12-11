"""Tests for PostgreSQL models, migrations, and Django Admin in ``puzzles``."""

from __future__ import annotations

import datetime
import importlib
from typing import Any

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, migrations, models, transaction
from django.db.models.deletion import ProtectedError

from puzzles import models as puzzle_models
from puzzles.admin import DailyChallengeAdmin, PuzzleAdmin, SolveJobAdmin
from puzzles.models import (
    DailyChallenge,
    Puzzle,
    SolveJob,
    generate_unique_job_token,
    generate_unique_slug,
)
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    KILLER_EASY_ZERO_GIVENS,
)


@pytest.mark.django_db
def test_classic_puzzle_creation_round_trip_and_auto_fields() -> None:
    """Classic puzzles populate slug/hash automatically and round-trip to domain models."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    assert puzzle.pk is None
    assert puzzle.slug == ""
    assert puzzle.variant == Puzzle.Variant.CLASSIC
    assert puzzle.canonical_hash == CLASSIC_EASY.canonical_hash()
    assert puzzle.cages_json == []

    puzzle.full_clean()
    puzzle.save()

    assert puzzle.pk is not None
    assert len(puzzle.slug) > 0
    assert puzzle.solution_status == Puzzle.SolutionStatus.PENDING
    assert puzzle.is_pool_puzzle is False

    reconstructed = puzzle.to_domain_puzzle()
    assert reconstructed == CLASSIC_EASY
    assert reconstructed.canonical_hash() == puzzle.canonical_hash


@pytest.mark.django_db
def test_killer_puzzle_creation_and_domain_round_trip() -> None:
    """Killer puzzles persist serialized cages and reconstruct identical domain models."""
    puzzle = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS, is_pool_puzzle=True)
    assert puzzle.variant == Puzzle.Variant.KILLER
    assert len(puzzle.cages_json) == len(KILLER_EASY_ZERO_GIVENS.cages)
    assert puzzle.is_pool_puzzle is True

    puzzle.full_clean()
    puzzle.save()

    loaded = Puzzle.objects.get(pk=puzzle.pk)
    reconstructed = loaded.to_domain_puzzle()
    assert reconstructed == KILLER_EASY_ZERO_GIVENS
    assert loaded.canonical_hash == KILLER_EASY_ZERO_GIVENS.canonical_hash()


@pytest.mark.django_db
def test_puzzle_populates_blank_canonical_hash_in_clean_and_save() -> None:
    """Blank canonical_hash is computed automatically in both clean() and save()."""
    puzzle_for_clean = Puzzle(
        variant=Puzzle.Variant.CLASSIC,
        givens=CLASSIC_EASY.to_string(),
    )
    assert puzzle_for_clean.canonical_hash == ""
    puzzle_for_clean.full_clean()
    assert puzzle_for_clean.canonical_hash == CLASSIC_EASY.canonical_hash()

    puzzle_for_save = Puzzle(
        variant=Puzzle.Variant.CLASSIC,
        givens=CLASSIC_EASY.to_string(),
    )
    assert puzzle_for_save.canonical_hash == ""
    puzzle_for_save.save()
    assert puzzle_for_save.canonical_hash == CLASSIC_EASY.canonical_hash()
    assert puzzle_for_save.slug != ""


@pytest.mark.django_db
def test_puzzle_created_by_set_null_on_user_delete() -> None:
    """Deleting the creating user sets Puzzle.created_by to None rather than cascading."""
    user_model = get_user_model()
    user = user_model.objects.create_user(username="setter")
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY, created_by=user)
    puzzle.save()

    user.delete()
    puzzle.refresh_from_db()
    assert puzzle.created_by is None


def test_puzzle_clean_rejects_invalid_givens_and_duplicates() -> None:
    """clean() rejects malformed givens strings and classic house duplicates."""
    short_givens = Puzzle(variant=Puzzle.Variant.CLASSIC, givens="123")
    with pytest.raises(ValidationError):
        short_givens.clean()

    duplicate_row = Puzzle(
        variant=Puzzle.Variant.CLASSIC,
        givens="55" + "0" * 79,
    )
    with pytest.raises(ValidationError):
        duplicate_row.clean()


def test_puzzle_clean_rejects_invalid_killer_cages() -> None:
    """clean() rejects Killer puzzles with missing, non-contiguous, or incomplete cages."""
    empty_killer = Puzzle(variant=Puzzle.Variant.KILLER, givens="0" * 81, cages_json=[])
    with pytest.raises(ValidationError):
        empty_killer.clean()

    non_contiguous_killer = Puzzle(
        variant=Puzzle.Variant.KILLER,
        givens="0" * 81,
        cages_json=[{"cells": [[0, 0], [0, 2]], "target_sum": 10}],
        require_full_cage_coverage=False,
    )
    with pytest.raises(ValidationError):
        non_contiguous_killer.clean()

    classic_with_cages = Puzzle(
        variant=Puzzle.Variant.CLASSIC,
        givens=CLASSIC_EASY.to_string(),
        cages_json=[{"cells": [[0, 0], [0, 1]], "target_sum": 8}],
    )
    with pytest.raises(ValidationError):
        classic_with_cages.clean()


def test_puzzle_clean_validates_solution_and_second_solution() -> None:
    """clean() validates solution strings as 81 digits in 1..9 when provided."""
    valid_solution = "".join(str(digit) for digit in CLASSIC_EASY_SOLUTION)
    valid_puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    valid_puzzle.solution = valid_solution
    valid_puzzle.second_solution = valid_solution
    valid_puzzle.clean()

    invalid_length = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    invalid_length.solution = "12345"
    with pytest.raises(ValidationError) as exc_info:
        invalid_length.clean()
    assert "solution" in exc_info.value.message_dict

    invalid_zero = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    invalid_zero.second_solution = "0" + valid_solution[1:]
    with pytest.raises(ValidationError) as exc_info:
        invalid_zero.clean()
    assert "second_solution" in exc_info.value.message_dict


@pytest.mark.django_db
def test_generate_unique_slug_retries_on_collision_and_raises_when_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """generate_unique_slug retries colliding tokens and raises RuntimeError if exhausted."""
    existing = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    existing.slug = "taken-slug"
    existing.save()

    candidates = iter(["taken-slug", "fresh-slug"])
    monkeypatch.setattr(
        puzzle_models.secrets,
        "token_urlsafe",
        lambda _nbytes: next(candidates),
    )
    assert generate_unique_slug(Puzzle, max_attempts=5) == "fresh-slug"

    monkeypatch.setattr(
        puzzle_models.secrets,
        "token_urlsafe",
        lambda _nbytes: "taken-slug",
    )
    with pytest.raises(RuntimeError, match="unique slug"):
        generate_unique_slug(Puzzle, max_attempts=3)


@pytest.mark.django_db
def test_generate_unique_job_token_retries_on_collision_and_raises_when_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """generate_unique_job_token retries colliding tokens and raises RuntimeError if exhausted."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    existing_job = SolveJob.objects.create(puzzle=puzzle)
    taken_value = existing_job.job_token
    fresh_value = f"{taken_value}-fresh"

    candidates = iter([taken_value, fresh_value])
    monkeypatch.setattr(
        puzzle_models.secrets,
        "token_urlsafe",
        lambda _nbytes: next(candidates),
    )
    assert generate_unique_job_token(SolveJob, max_attempts=5) == fresh_value

    monkeypatch.setattr(
        puzzle_models.secrets,
        "token_urlsafe",
        lambda _nbytes: taken_value,
    )
    with pytest.raises(RuntimeError, match="unique job token"):
        generate_unique_job_token(SolveJob, max_attempts=3)


@pytest.mark.django_db
def test_solve_job_lifecycle_and_terminal_property() -> None:
    """SolveJob auto-generates job_token and tracks terminal statuses accurately."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()

    job = SolveJob.objects.create(puzzle=puzzle)
    assert len(job.job_token) > 0
    assert job.mode == SolveJob.Mode.SOLVE
    assert job.status == SolveJob.Status.PENDING
    assert job.is_terminal is False

    for status, expected_terminal in (
        (SolveJob.Status.PENDING, False),
        (SolveJob.Status.RUNNING, False),
        (SolveJob.Status.SUCCEEDED, True),
        (SolveJob.Status.FAILED, True),
        (SolveJob.Status.TIMEOUT, True),
    ):
        job.status = status
        job.save(update_fields=["status"])
        assert job.is_terminal is expected_terminal

    job_pk = job.pk
    puzzle.delete()
    assert not SolveJob.objects.filter(pk=job_pk).exists()


@pytest.mark.django_db
def test_daily_challenge_unique_constraint_and_protect_on_delete() -> None:
    """DailyChallenge enforces unique (challenge_date, variant) and protects referenced puzzles."""
    classic_puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    classic_puzzle.save()
    killer_puzzle = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS)
    killer_puzzle.save()

    day = datetime.date(2026, 12, 11)
    DailyChallenge.objects.create(
        challenge_date=day,
        variant=Puzzle.Variant.CLASSIC,
        puzzle=classic_puzzle,
    )
    DailyChallenge.objects.create(
        challenge_date=day,
        variant=Puzzle.Variant.KILLER,
        puzzle=killer_puzzle,
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        DailyChallenge.objects.create(
            challenge_date=day,
            variant=Puzzle.Variant.CLASSIC,
            puzzle=classic_puzzle,
        )

    with pytest.raises(ProtectedError):
        classic_puzzle.delete()


def test_model_meta_and_initial_migration_indexes_and_constraints() -> None:
    """Model _meta and 0001_initial migration declare required indexes and constraints."""
    canonical_hash_field: Any = Puzzle._meta.get_field("canonical_hash")
    slug_field: Any = Puzzle._meta.get_field("slug")
    assert canonical_hash_field.db_index is True
    assert slug_field.unique is True

    puzzle_index_names = {idx.name for idx in Puzzle._meta.indexes}
    assert "puzzle_pool_lookup_idx" in puzzle_index_names

    job_index_names = {idx.name for idx in SolveJob._meta.indexes}
    assert "solvejob_puzzle_status_idx" in job_index_names

    daily_constraint_names = {constraint.name for constraint in DailyChallenge._meta.constraints}
    assert "unique_daily_challenge_per_variant" in daily_constraint_names

    initial_migration = importlib.import_module("puzzles.migrations.0001_initial")
    operations = initial_migration.Migration.operations

    puzzle_create_ops = [
        op for op in operations if isinstance(op, migrations.CreateModel) and op.name == "Puzzle"
    ]
    assert len(puzzle_create_ops) == 1
    puzzle_fields = dict(puzzle_create_ops[0].fields)
    assert puzzle_fields["canonical_hash"].db_index is True
    assert puzzle_fields["slug"].unique is True

    added_index_names = {op.index.name for op in operations if isinstance(op, migrations.AddIndex)}
    assert {"puzzle_pool_lookup_idx", "solvejob_puzzle_status_idx"} <= added_index_names

    added_constraints = [
        op.constraint for op in operations if isinstance(op, migrations.AddConstraint)
    ]
    assert any(
        isinstance(constraint, models.UniqueConstraint)
        and constraint.name == "unique_daily_challenge_per_variant"
        for constraint in added_constraints
    )


def test_django_admin_registrations_and_formatted_json_previews() -> None:
    """Admin registers all puzzle models and formats cage/step JSON safely."""
    assert admin.site.is_registered(Puzzle)
    assert admin.site.is_registered(SolveJob)
    assert admin.site.is_registered(DailyChallenge)

    assert isinstance(admin.site._registry[Puzzle], PuzzleAdmin)
    assert isinstance(admin.site._registry[SolveJob], SolveJobAdmin)
    assert isinstance(admin.site._registry[DailyChallenge], DailyChallengeAdmin)

    puzzle_admin = PuzzleAdmin(Puzzle, admin.site)
    puzzle = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS)
    puzzle.steps_json = [{"technique": "naked_single", "explanation": "<script>alert(1)</script>"}]

    cages_html = puzzle_admin.formatted_cages_json(puzzle)
    assert cages_html.startswith("<pre>")
    assert cages_html.endswith("</pre>")
    assert "&quot;target_sum&quot;" in cages_html

    steps_html = puzzle_admin.formatted_steps_json(puzzle)
    assert steps_html.startswith("<pre>")
    assert steps_html.endswith("</pre>")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in steps_html
    assert "<script>" not in steps_html
