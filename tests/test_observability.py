"""Unit tests for request/task correlation IDs, /ops/metrics/, and stale job cleanup."""

from __future__ import annotations

import datetime
import io
import json
import logging
import os
import struct
import zlib
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.utils import timezone

from config.logging_utils import (
    DEFAULT_CORRELATION_ID,
    CorrelationIdFilter,
    JsonLogFormatter,
    generate_correlation_id,
    get_correlation_id,
    reset_correlation_id,
    sanitize_correlation_id,
    set_correlation_id,
)
from puzzles import tasks as puzzles_tasks
from puzzles.models import OCRImportJob, Puzzle, SolveJob
from puzzles.services import solver_service
from puzzles.services.ocr_service import OCRExtractionResult
from puzzles.tasks import process_ocr_import_task, solve_puzzle_task
from tests.sudoku_engine.fixtures import CLASSIC_EASY


def _create_user(*, username: str, is_staff: bool = False) -> Any:
    """Create a persisted user via the active custom user model.

    Args:
        username: Unique username for the test user.
        is_staff: Whether the user should have staff privileges.

    Returns:
        Persisted user model instance.
    """
    user_model = get_user_model()
    return user_model.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        is_staff=is_staff,
    )


def _make_minimal_png() -> bytes:
    """Build a minimal valid 1x1 PNG byte stream for OCR upload tests.

    Returns:
        Valid PNG bytes starting with the 8-byte PNG signature.
    """

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = zlib.compress(b"\x00\xff\xff\xff")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", raw_scanline)
        + _chunk(b"IEND", b"")
    )


def test_correlation_id_helpers_and_log_filter() -> None:
    """Verify contextvar helpers, sanitization, and CorrelationIdFilter JSON output."""
    assert get_correlation_id() == DEFAULT_CORRELATION_ID

    generated = generate_correlation_id()
    assert len(generated) == 16
    assert sanitize_correlation_id(generated) == generated
    assert sanitize_correlation_id("req_ABC-123") == "req_ABC-123"
    assert sanitize_correlation_id("  trimmed-id  ") == "trimmed-id"
    assert sanitize_correlation_id("") is None
    assert sanitize_correlation_id("bad\nid") is None
    assert sanitize_correlation_id("bad id with spaces") is None
    assert sanitize_correlation_id("a" * 65) is None

    token = set_correlation_id("trace-xyz-42")
    try:
        assert get_correlation_id() == "trace-xyz-42"
        record = logging.LogRecord(
            name="config.middleware",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        log_filter = CorrelationIdFilter()
        assert log_filter.filter(record) is True
        parsed = json.loads(JsonLogFormatter().format(record))
        assert parsed["correlation_id"] == "trace-xyz-42"
    finally:
        reset_correlation_id(token)

    assert get_correlation_id() == DEFAULT_CORRELATION_ID


@pytest.mark.django_db
def test_request_correlation_middleware_generates_and_logs(
    client: Client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify middleware generates X-Request-ID, logs completion, and resets context."""
    with caplog.at_level(logging.INFO, logger="config.middleware"):
        response = client.get("/healthz/")

    assert response.status_code == 200
    request_id = response.headers.get("X-Request-ID")
    assert request_id is not None
    assert len(request_id) == 16
    assert sanitize_correlation_id(request_id) == request_id
    assert get_correlation_id() == DEFAULT_CORRELATION_ID

    completion_records = [
        rec for rec in caplog.records if getattr(rec, "event", None) == "http_request_completed"
    ]
    assert len(completion_records) == 1
    rec = completion_records[0]
    assert getattr(rec, "method", None) == "GET"
    assert getattr(rec, "path", None) == "/healthz/"
    assert getattr(rec, "status_code", None) == 200
    assert isinstance(getattr(rec, "duration_ms", None), float)


@pytest.mark.django_db
def test_request_correlation_middleware_passthrough_and_sanitization(client: Client) -> None:
    """Verify valid X-Request-ID passes through and malformed headers are replaced."""
    valid_id = "edge-req_9876543210"
    resp_valid = client.get("/healthz/", headers={"X-Request-ID": valid_id})
    assert resp_valid.status_code == 200
    assert resp_valid.headers.get("X-Request-ID") == valid_id

    resp_bad_chars = client.get("/healthz/", headers={"X-Request-ID": "bad id; drop table"})
    assert resp_bad_chars.status_code == 200
    generated_a = resp_bad_chars.headers.get("X-Request-ID")
    assert generated_a is not None
    assert generated_a != "bad id; drop table"
    assert len(generated_a) == 16

    resp_too_long = client.get("/healthz/", headers={"X-Request-ID": "x" * 80})
    assert resp_too_long.status_code == 200
    generated_b = resp_too_long.headers.get("X-Request-ID")
    assert generated_b is not None
    assert len(generated_b) == 16


@pytest.mark.django_db
def test_solve_puzzle_task_binds_and_resets_correlation_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify solve_puzzle_task logs propagated correlation_id and resets context."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()
    job = SolveJob.objects.create(puzzle=puzzle, mode=SolveJob.Mode.SOLVE)

    assert get_correlation_id() == DEFAULT_CORRELATION_ID
    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = solve_puzzle_task.func(solve_job_id=job.pk, correlation_id="solve-corr-123")

    assert result["status"] == SolveJob.Status.SUCCEEDED
    assert get_correlation_id() == DEFAULT_CORRELATION_ID
    succeeded_records = [
        rec for rec in caplog.records if getattr(rec, "event", None) == "solve_task_succeeded"
    ]
    assert len(succeeded_records) == 1
    assert getattr(succeeded_records[0], "correlation_id", None) == "solve-corr-123"


@pytest.mark.django_db
def test_process_ocr_import_task_binds_and_resets_correlation_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify process_ocr_import_task logs propagated correlation_id and purges temp file."""
    job = OCRImportJob.objects.create()
    staged_file = tmp_path / "sudoku_ocr_test123.png"
    staged_file.write_bytes(_make_minimal_png())

    monkeypatch.setattr(
        "puzzles.tasks.extract_sudoku_from_image",
        lambda _path: OCRExtractionResult(
            grid=CLASSIC_EASY.to_string(),
            confidences=(0.95,) * 81,
            low_confidence_cells=(),
        ),
    )

    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        outcome = process_ocr_import_task.func(
            job.pk,
            str(staged_file),
            correlation_id="ocr-corr-456",
        )

    assert outcome["status"] == OCRImportJob.Status.SUCCEEDED
    assert not staged_file.exists()
    assert get_correlation_id() == DEFAULT_CORRELATION_ID
    ocr_records = [
        rec for rec in caplog.records if getattr(rec, "event", None) == "ocr_task_succeeded"
    ]
    assert len(ocr_records) == 1
    assert getattr(ocr_records[0], "correlation_id", None) == "ocr-corr-456"


@pytest.mark.django_db
def test_solve_or_enqueue_and_ocr_view_propagate_correlation_id(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify solver_service and ocr_import_view pass active correlation_id on enqueue."""
    cache.clear()
    captured_solve: list[dict[str, Any]] = []

    def _fake_solve_enqueue(_task_obj: Any, *args: Any, **kwargs: Any) -> None:
        captured_solve.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(puzzles_tasks, "enqueue_on_commit", _fake_solve_enqueue)
    token = set_correlation_id("req-solve-777")
    try:
        dispatch = solver_service.solve_or_enqueue(CLASSIC_EASY, force_async=True)
    finally:
        reset_correlation_id(token)

    assert dispatch.source == "async"
    assert len(captured_solve) == 1
    assert captured_solve[0]["kwargs"]["correlation_id"] == "req-solve-777"

    captured_ocr: list[dict[str, Any]] = []

    def _fake_ocr_enqueue(_task_obj: Any, *args: Any, **kwargs: Any) -> None:
        captured_ocr.append({"args": args, "kwargs": kwargs})
        # Clean up staged temp file since the fake enqueue won't run the task.
        if len(args) >= 2:
            Path(str(args[1])).unlink(missing_ok=True)

    monkeypatch.setattr("puzzles.views.enqueue_on_commit", _fake_ocr_enqueue)
    upload = SimpleUploadedFile("board.png", _make_minimal_png(), "image/png")
    response = client.post(
        "/import/ocr/",
        data={"image": upload},
        headers={"X-Request-ID": "req-ocr-888"},
    )

    assert response.status_code == 202
    assert response.headers.get("X-Request-ID") == "req-ocr-888"
    assert len(captured_ocr) == 1
    assert captured_ocr[0]["kwargs"]["correlation_id"] == "req-ocr-888"


@pytest.mark.django_db
def test_ops_metrics_auth_enforces_staff_only(client: Client) -> None:
    """Verify /ops/metrics/ returns 403 for anonymous and non-staff users."""
    anon_resp = client.get("/ops/metrics/")
    assert anon_resp.status_code == 403
    assert anon_resp.json()["error"] == "forbidden"

    regular_user = _create_user(username="regular_ops_user", is_staff=False)
    client.force_login(regular_user)
    non_staff_resp = client.get("/ops/metrics/")
    assert non_staff_resp.status_code == 403
    assert non_staff_resp.json()["error"] == "forbidden"


@pytest.mark.django_db
def test_ops_metrics_staff_returns_metrics_and_degrades_redis_gracefully(client: Client) -> None:
    """Verify /ops/metrics/ returns accurate counts, latency percentiles, and Redis status."""
    staff_user = _create_user(username="staff_ops_user", is_staff=True)
    client.force_login(staff_user)

    pool_puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY, is_pool_puzzle=True)
    pool_puzzle.difficulty_tier = Puzzle.DifficultyTier.EASY
    pool_puzzle.save()

    now = timezone.now()
    for duration in (10.0, 20.0, 30.0, 40.0, 100.0):
        SolveJob.objects.create(
            puzzle=pool_puzzle,
            status=SolveJob.Status.SUCCEEDED,
            duration_ms=duration,
            finished_at=now,
        )
    SolveJob.objects.create(puzzle=pool_puzzle, status=SolveJob.Status.PENDING)
    OCRImportJob.objects.create(status=OCRImportJob.Status.FAILED)

    with patch("django_rq.get_queue", side_effect=ConnectionError("redis offline")):
        resp = client.get("/ops/metrics/")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["solve_jobs"]["succeeded"] == 5
    assert payload["solve_jobs"]["pending"] == 1
    assert payload["ocr_jobs"]["failed"] == 1
    assert payload["pool_stock"]["classic"]["easy"] == 1
    assert payload["solve_latency_ms"]["count"] == 5
    assert payload["solve_latency_ms"]["p50"] == 30.0
    assert payload["solve_latency_ms"]["p95"] == 88.0
    assert payload["redis"]["status"] == "unavailable"
    assert payload["redis"]["error"] == "ConnectionError"


@pytest.mark.django_db
def test_cleanup_stale_jobs_dry_run_and_delete(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify cleanup_stale_jobs supports --dry-run and deletes stale rows and temp files."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()

    stale_time = timezone.now() - datetime.timedelta(hours=48)
    fresh_time = timezone.now() - datetime.timedelta(hours=1)

    stale_done_solve = SolveJob.objects.create(puzzle=puzzle, status=SolveJob.Status.SUCCEEDED)
    stale_stuck_solve = SolveJob.objects.create(puzzle=puzzle, status=SolveJob.Status.RUNNING)
    fresh_solve = SolveJob.objects.create(puzzle=puzzle, status=SolveJob.Status.PENDING)

    SolveJob.objects.filter(pk__in=[stale_done_solve.pk, stale_stuck_solve.pk]).update(
        created_at=stale_time
    )
    SolveJob.objects.filter(pk=fresh_solve.pk).update(created_at=fresh_time)

    stale_ocr = OCRImportJob.objects.create(
        status=OCRImportJob.Status.FAILED,
        error_message="Failed reading sudoku_ocr_referenced_token.png",
    )
    fresh_ocr = OCRImportJob.objects.create(status=OCRImportJob.Status.PENDING)
    OCRImportJob.objects.filter(pk=stale_ocr.pk).update(created_at=stale_time)
    OCRImportJob.objects.filter(pk=fresh_ocr.pk).update(created_at=fresh_time)

    stale_temp_file = tmp_path / "sudoku_ocr_oldfile123.png"
    stale_temp_file.write_bytes(b"old")
    old_epoch = stale_time.timestamp()
    os.utime(stale_temp_file, (old_epoch, old_epoch))

    referenced_temp_file = tmp_path / "sudoku_ocr_referenced_token.png"
    referenced_temp_file.write_bytes(b"referenced")

    fresh_temp_file = tmp_path / "sudoku_ocr_freshfile456.png"
    fresh_temp_file.write_bytes(b"fresh")

    with override_settings(OCR_TEMP_DIR=str(tmp_path)):
        dry_out = io.StringIO()
        with caplog.at_level(logging.INFO, logger="puzzles.management.commands.cleanup_stale_jobs"):
            call_command(
                "cleanup_stale_jobs", "--older-than-hours", "24", "--dry-run", stdout=dry_out
            )

        assert "[dry-run]" in dry_out.getvalue()
        assert "2 SolveJob(s)" in dry_out.getvalue()
        assert "1 OCRImportJob(s)" in dry_out.getvalue()
        assert "2 temp OCR file(s)" in dry_out.getvalue()
        assert SolveJob.objects.count() == 3
        assert OCRImportJob.objects.count() == 2
        assert stale_temp_file.exists()
        assert referenced_temp_file.exists()
        assert fresh_temp_file.exists()

        real_out = io.StringIO()
        call_command("cleanup_stale_jobs", "--older-than-hours", "24", stdout=real_out)

        assert (
            "Deleted 2 SolveJob(s), 1 OCRImportJob(s), and 2 temp OCR file(s)"
            in real_out.getvalue()
        )
        assert list(SolveJob.objects.values_list("pk", flat=True)) == [fresh_solve.pk]
        assert list(OCRImportJob.objects.values_list("pk", flat=True)) == [fresh_ocr.pk]
        assert not stale_temp_file.exists()
        assert not referenced_temp_file.exists()
        assert fresh_temp_file.exists()


@pytest.mark.django_db
def test_cleanup_stale_jobs_rejects_non_positive_hours() -> None:
    """Verify cleanup_stale_jobs raises CommandError for non-positive --older-than-hours."""
    with pytest.raises(CommandError, match="positive"):
        call_command("cleanup_stale_jobs", "--older-than-hours", "0")
