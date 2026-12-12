"""Django admin registrations for Sudoku puzzles, solve jobs, and daily challenges."""

from __future__ import annotations

import json

from django.contrib import admin
from django.utils.html import format_html

from puzzles.models import (
    DailyChallenge,
    OCRImportJob,
    Puzzle,
    SavedPuzzle,
    SolveAttempt,
    SolveJob,
)

__all__ = [
    "DailyChallengeAdmin",
    "OCRImportJobAdmin",
    "PuzzleAdmin",
    "SavedPuzzleAdmin",
    "SolveAttemptAdmin",
    "SolveJobAdmin",
]


@admin.register(Puzzle)
class PuzzleAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.Puzzle``."""

    list_display = (
        "slug",
        "variant",
        "solution_status",
        "difficulty_tier",
        "difficulty_score",
        "is_pool_puzzle",
        "created_at",
    )
    list_filter = (
        "variant",
        "solution_status",
        "difficulty_tier",
        "is_pool_puzzle",
        "created_at",
    )
    search_fields = ("slug", "canonical_hash", "givens")
    readonly_fields = (
        "slug",
        "canonical_hash",
        "created_at",
        "updated_at",
        "formatted_cages_json",
        "formatted_steps_json",
    )

    @admin.display(description="Cages (formatted JSON)")
    def formatted_cages_json(self, obj: Puzzle) -> str:
        """Render ``obj.cages_json`` as indented JSON inside a safe ``<pre>`` block.

        Args:
            obj: Puzzle instance being inspected in the admin change view.

        Returns:
            Escaped HTML string wrapping pretty-printed cage JSON.
        """
        pretty = json.dumps(obj.cages_json, indent=2, sort_keys=True)
        return format_html("<pre>{}</pre>", pretty)

    @admin.display(description="Steps (formatted JSON)")
    def formatted_steps_json(self, obj: Puzzle) -> str:
        """Render ``obj.steps_json`` as indented JSON inside a safe ``<pre>`` block.

        Args:
            obj: Puzzle instance being inspected in the admin change view.

        Returns:
            Escaped HTML string wrapping pretty-printed solve-step JSON.
        """
        pretty = json.dumps(obj.steps_json, indent=2, sort_keys=True)
        return format_html("<pre>{}</pre>", pretty)


@admin.register(SolveJob)
class SolveJobAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.SolveJob``."""

    list_display = (
        "job_token",
        "puzzle",
        "mode",
        "status",
        "duration_ms",
        "created_at",
        "finished_at",
    )
    list_filter = ("mode", "status", "created_at")
    search_fields = ("job_token", "task_id", "puzzle__slug")
    readonly_fields = (
        "job_token",
        "task_id",
        "created_at",
        "started_at",
        "finished_at",
    )


@admin.register(DailyChallenge)
class DailyChallengeAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.DailyChallenge``."""

    list_display = ("challenge_date", "variant", "puzzle", "published_at")
    list_filter = ("variant", "challenge_date")
    search_fields = ("puzzle__slug", "puzzle__canonical_hash")
    readonly_fields = ("published_at",)


@admin.register(SolveAttempt)
class SolveAttemptAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.SolveAttempt``."""

    list_display = (
        "puzzle",
        "user",
        "daily_challenge",
        "elapsed_seconds",
        "hints_used",
        "mistakes_count",
        "completed_at",
    )
    list_filter = ("completed_at", "puzzle__variant")
    search_fields = ("puzzle__slug", "user__username", "session_token")
    readonly_fields = ("completed_at",)


@admin.register(SavedPuzzle)
class SavedPuzzleAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.SavedPuzzle``."""

    list_display = ("user", "puzzle", "title", "created_at")
    list_filter = ("created_at", "puzzle__variant")
    search_fields = ("user__username", "puzzle__slug", "title")
    readonly_fields = ("created_at",)


@admin.register(OCRImportJob)
class OCRImportJobAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``puzzles.OCRImportJob``."""

    list_display = (
        "job_token",
        "status",
        "duration_ms",
        "created_at",
        "finished_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("job_token", "extracted_grid")
    readonly_fields = (
        "job_token",
        "created_at",
        "started_at",
        "finished_at",
    )
