"""Management command to prune stale background solve/OCR jobs and temp OCR files."""

from __future__ import annotations

import datetime
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from puzzles.models import OCRImportJob, SolveJob

logger = logging.getLogger(__name__)

_OCR_TEMP_FILENAME_RE = re.compile(r"sudoku_ocr_[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp)")


def _collect_stale_ocr_temp_files(
    *,
    temp_dir: Path,
    cutoff_timestamp: float,
    referenced_error_messages: list[str],
) -> list[Path]:
    """Identify lingering staged OCR temp files eligible for cleanup.

    Includes both ``sudoku_ocr_*`` files in ``temp_dir`` older than
    ``cutoff_timestamp`` and any ``sudoku_ocr_*`` files inside ``temp_dir``
    referenced by stale ``OCRImportJob`` error messages.

    Args:
        temp_dir: Resolved directory containing staged OCR temporary images.
        cutoff_timestamp: POSIX timestamp threshold below which temp files are stale.
        referenced_error_messages: Error messages from stale ``OCRImportJob`` rows.

    Returns:
        Sorted list of existing temporary file paths inside ``temp_dir`` to remove.
    """
    if not temp_dir.is_dir():
        return []

    resolved_dir = temp_dir.resolve()
    candidates: set[Path] = set()

    for entry in resolved_dir.glob("sudoku_ocr_*"):
        if not entry.is_file():
            continue
        try:
            if entry.stat().st_mtime < cutoff_timestamp:
                candidates.add(entry.resolve())
        except OSError:
            continue

    for message in referenced_error_messages:
        for match in _OCR_TEMP_FILENAME_RE.findall(message):
            referenced_path = (resolved_dir / match).resolve()
            if referenced_path.parent == resolved_dir and referenced_path.is_file():
                candidates.add(referenced_path)

    return sorted(candidates)


class Command(BaseCommand):
    """Delete stale ``SolveJob`` and ``OCRImportJob`` records and lingering OCR temp files."""

    help = "Delete stale SolveJob and OCRImportJob rows older than a cutoff and purge temp files."

    def add_arguments(self, parser: CommandParser) -> None:
        """Register CLI options for stale job cleanup.

        Args:
            parser: Django management command argument parser.
        """
        parser.add_argument(
            "--older-than-hours",
            type=float,
            default=24.0,
            help="Delete jobs and temp OCR files older than this many hours (default: 24).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Report matching records and temp files without deleting anything.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Execute stale job and temp OCR file cleanup or dry-run reporting.

        Args:
            *args: Positional management command arguments (unused).
            **options: Parsed CLI options dictionary.

        Raises:
            CommandError: If ``--older-than-hours`` is not a positive number.
        """
        _ = args
        older_than_hours: float = float(options["older_than_hours"])
        dry_run: bool = bool(options["dry_run"])

        if older_than_hours <= 0:
            msg = "--older-than-hours must be a positive number."
            raise CommandError(msg)

        cutoff = timezone.now() - datetime.timedelta(hours=older_than_hours)
        stale_solve_qs = SolveJob.objects.filter(created_at__lt=cutoff)
        stale_ocr_qs = OCRImportJob.objects.filter(created_at__lt=cutoff)

        solve_job_count = stale_solve_qs.count()
        ocr_job_count = stale_ocr_qs.count()
        ocr_error_messages = list(stale_ocr_qs.values_list("error_message", flat=True))

        temp_dir = Path(getattr(settings, "OCR_TEMP_DIR", tempfile.gettempdir()))
        stale_temp_files = _collect_stale_ocr_temp_files(
            temp_dir=temp_dir,
            cutoff_timestamp=cutoff.timestamp(),
            referenced_error_messages=ocr_error_messages,
        )

        if dry_run:
            logger.info(
                "Dry-run stale job cleanup: solve_jobs=%d ocr_jobs=%d temp_files=%d",
                solve_job_count,
                ocr_job_count,
                len(stale_temp_files),
                extra={
                    "event": "cleanup_stale_jobs_dry_run",
                    "older_than_hours": older_than_hours,
                    "dry_run": True,
                    "solve_jobs": solve_job_count,
                    "ocr_jobs": ocr_job_count,
                    "temp_files": len(stale_temp_files),
                },
            )
            self.stdout.write(
                f"[dry-run] Would delete {solve_job_count} SolveJob(s), "
                f"{ocr_job_count} OCRImportJob(s), and {len(stale_temp_files)} temp OCR file(s) "
                f"older than {older_than_hours:g}h."
            )
            return

        deleted_solve_jobs, _ = stale_solve_qs.delete()
        deleted_ocr_jobs, _ = stale_ocr_qs.delete()

        purged_temp_files = 0
        for file_path in stale_temp_files:
            try:
                file_path.unlink(missing_ok=True)
                purged_temp_files += 1
            except OSError:
                logger.warning(
                    "Failed to remove stale OCR temp file %s",
                    file_path.name,
                    extra={
                        "event": "cleanup_stale_jobs_unlink_error",
                        "temp_file": file_path.name,
                    },
                )

        logger.info(
            "Cleaned up stale jobs: solve_jobs=%d ocr_jobs=%d temp_files=%d",
            deleted_solve_jobs,
            deleted_ocr_jobs,
            purged_temp_files,
            extra={
                "event": "cleanup_stale_jobs_completed",
                "older_than_hours": older_than_hours,
                "dry_run": False,
                "deleted_solve_jobs": deleted_solve_jobs,
                "deleted_ocr_jobs": deleted_ocr_jobs,
                "purged_temp_files": purged_temp_files,
            },
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {deleted_solve_jobs} SolveJob(s), "
                f"{deleted_ocr_jobs} OCRImportJob(s), and {purged_temp_files} temp OCR file(s) "
                f"older than {older_than_hours:g}h."
            )
        )
