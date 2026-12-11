"""Management command to generate or enqueue scheduled daily Sudoku challenges."""

from __future__ import annotations

import datetime
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from puzzles.tasks import generate_daily_challenges_task


class Command(BaseCommand):
    """Generate or enqueue Classic and Killer daily Sudoku challenges."""

    help = "Generate or enqueue scheduled Classic and Killer daily Sudoku challenges."

    def add_arguments(self, parser: CommandParser) -> None:
        """Register CLI options for daily challenge scheduling.

        Args:
            parser: Django management command argument parser.
        """
        parser.add_argument(
            "--days-ahead",
            type=int,
            default=7,
            help="Number of consecutive UTC days to schedule starting from --start-date.",
        )
        parser.add_argument(
            "--start-date",
            type=str,
            default=None,
            help="Optional ISO-8601 start date (YYYY-MM-DD). Defaults to current UTC date.",
        )
        parser.add_argument(
            "--sync",
            action="store_true",
            default=False,
            help="Execute generation synchronously via .call() instead of enqueueing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Validate options and execute or enqueue ``generate_daily_challenges_task``.

        Args:
            *args: Positional management command arguments (unused).
            **options: Parsed CLI options dictionary.

        Raises:
            CommandError: If ``--days-ahead`` is less than 1 or ``--start-date`` is invalid.
        """
        days_ahead: int = options["days_ahead"]
        start_date: str | None = options["start_date"]
        run_sync: bool = bool(options["sync"])

        if days_ahead < 1:
            msg = "--days-ahead must be at least 1."
            raise CommandError(msg)

        if start_date is not None:
            try:
                datetime.date.fromisoformat(start_date)
            except ValueError as exc:
                msg = f"Invalid --start-date {start_date!r}; expected ISO format YYYY-MM-DD."
                raise CommandError(msg) from exc

        if run_sync:
            summary = generate_daily_challenges_task.call(
                days_ahead=days_ahead,
                start_date_iso=start_date,
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"Generated daily challenges: created={summary['created']} "
                    f"skipped={summary['skipped']} start_date={summary['start_date']} "
                    f"days_ahead={summary['days_ahead']}"
                )
            )
            return

        task_result = generate_daily_challenges_task.enqueue(
            days_ahead=days_ahead,
            start_date_iso=start_date,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Enqueued daily challenge generation task (id={task_result.id}, "
                f"days_ahead={days_ahead}, start_date={start_date or 'today'})"
            )
        )
