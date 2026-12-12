"""Django 6.0 native background tasks and transaction-safe enqueue helpers."""

from __future__ import annotations

import contextvars
import datetime
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Final, Protocol

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.tasks import task
from django.utils import timezone

from config.logging_utils import (
    DEFAULT_CORRELATION_ID,
    generate_correlation_id,
    get_correlation_id,
    reset_correlation_id,
    sanitize_correlation_id,
    set_correlation_id,
)
from puzzles.models import DailyChallenge, OCRImportJob, Puzzle, SolveJob
from puzzles.services.ocr_service import extract_sudoku_from_image
from sudoku_engine.exceptions import SolverTimeoutError
from sudoku_engine.generator import generate_classic_puzzle, generate_killer_puzzle
from sudoku_engine.models import DifficultyTier, PuzzleVariant, SolveStatus
from sudoku_engine.solver import solve_puzzle

__all__ = [
    "DEFAULT_GENERATOR_TASK_TIMEOUT_SECONDS",
    "DEFAULT_SOLVER_TASK_TIMEOUT_SECONDS",
    "EnqueueableTask",
    "enqueue_on_commit",
    "generate_daily_challenges_task",
    "generate_token",
    "ping_worker",
    "process_ocr_import_task",
    "replenish_puzzle_pool_task",
    "send_account_email_task",
    "solve_puzzle_task",
]

logger = logging.getLogger(__name__)

DEFAULT_SOLVER_TASK_TIMEOUT_SECONDS: Final[float] = 15.0
DEFAULT_GENERATOR_TASK_TIMEOUT_SECONDS: Final[float] = 20.0


def _get_solver_task_timeout_seconds() -> float:
    """Return the configured wall-clock timeout budget for ``solve_puzzle_task``."""
    raw = getattr(settings, "SOLVER_TASK_TIMEOUT_SECONDS", DEFAULT_SOLVER_TASK_TIMEOUT_SECONDS)
    timeout = float(raw)
    if timeout <= 0.0:
        return DEFAULT_SOLVER_TASK_TIMEOUT_SECONDS
    return timeout


def _get_generator_task_timeout_seconds() -> float:
    """Return the configured wall-clock timeout budget for ``replenish_puzzle_pool_task``."""
    raw = getattr(
        settings,
        "GENERATOR_TASK_TIMEOUT_SECONDS",
        DEFAULT_GENERATOR_TASK_TIMEOUT_SECONDS,
    )
    timeout = float(raw)
    if timeout <= 0.0:
        return DEFAULT_GENERATOR_TASK_TIMEOUT_SECONDS
    return timeout


class EnqueueableTask(Protocol):
    """Structural protocol for Django 6.0 ``Task`` objects."""

    def enqueue(self, *args: Any, **kwargs: Any) -> Any:
        """Enqueue a task with JSON-serializable arguments."""
        ...


def generate_token(nbytes: int = 16) -> str:
    """Generate a cryptographically secure URL-safe random token.

    Args:
        nbytes: Number of random entropy bytes to encode. Must be positive.

    Returns:
        A URL-safe base64 token string generated via ``secrets.token_urlsafe``.

    Raises:
        ValueError: If ``nbytes`` is less than 1.
    """
    if nbytes < 1:
        msg = "nbytes must be a positive integer."
        raise ValueError(msg)
    return secrets.token_urlsafe(nbytes)


@task(queue_name="default")
def ping_worker(correlation_id: str) -> dict[str, str]:
    """Run a diagnostic background task verifying worker execution and logging.

    Args:
        correlation_id: Caller-supplied identifier used to correlate enqueue and
            execution logs across web and worker processes.

    Returns:
        A JSON-serializable payload confirming worker execution metadata.
    """
    started = time.perf_counter()
    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
    logger.info(
        "Executed ping_worker diagnostic task",
        extra={
            "event": "task_ping_worker",
            "correlation_id": correlation_id,
            "queue_name": "default",
            "duration_ms": duration_ms,
        },
    )
    return {
        "status": "pong",
        "correlation_id": correlation_id,
        "queue": "default",
    }


def enqueue_on_commit(
    task_obj: EnqueueableTask,
    *args: Any,
    using: str | None = None,
    **kwargs: Any,
) -> None:
    """Schedule a Django 6.0 task to be enqueued only after database commit.

    Registering ``task_obj.enqueue`` via ``transaction.on_commit`` guarantees
    external workers never read uncommitted database rows if the surrounding
    atomic block is still open or rolls back.

    Args:
        task_obj: Django 6.0 ``Task`` instance (including ``task.using(...)``).
        *args: Positional JSON-serializable arguments forwarded to ``enqueue``.
        using: Optional database connection alias for ``transaction.on_commit``.
        **kwargs: Keyword JSON-serializable arguments forwarded to ``enqueue``.
    """

    def _enqueue_after_commit() -> None:
        task_obj.enqueue(*args, **kwargs)

    transaction.on_commit(_enqueue_after_commit, using=using)


def _bind_task_correlation_id(
    correlation_id: str | None,
) -> tuple[str, contextvars.Token[str]]:
    """Resolve and bind a sanitized correlation ID for a background task execution.

    Uses the caller-supplied ``correlation_id`` when valid, otherwise preserves
    an active non-default context correlation ID or generates a fresh hex ID.

    Args:
        correlation_id: Optional caller-supplied correlation identifier.

    Returns:
        A ``(bound_id, token)`` tuple; callers must pass ``token`` to
        :func:`config.logging_utils.reset_correlation_id` in a ``finally`` block.
    """
    bound_id = sanitize_correlation_id(correlation_id)
    if bound_id is None:
        current_id = get_correlation_id()
        bound_id = current_id if current_id != DEFAULT_CORRELATION_ID else generate_correlation_id()
    return bound_id, set_correlation_id(bound_id)


@task(queue_name="solver")
def solve_puzzle_task(
    solve_job_id: int,
    correlation_id: str | None = None,
) -> dict[str, object]:
    """Execute a background Sudoku solve job with row-locked state transitions.

    Transitions the ``SolveJob`` from ``pending`` to ``running`` under a short
    ``select_for_update()`` transaction, releases the database lock while running
    the exact solver, and atomically persists the outcome and cache artifacts.
    Re-running on an already-terminal job is an idempotent no-op.

    Args:
        solve_job_id: Primary key of the :class:`puzzles.models.SolveJob` row.
        correlation_id: Optional request correlation ID propagated from the
            enqueuing web request for end-to-end log tracing.

    Returns:
        A JSON-serializable summary dictionary describing the task outcome.
    """
    bound_cid, cid_token = _bind_task_correlation_id(correlation_id)
    try:
        with transaction.atomic():
            job = (
                SolveJob.objects.select_for_update()
                .select_related("puzzle")
                .filter(pk=solve_job_id)
                .first()
            )
            if job is None:
                logger.warning(
                    "SolveJob %s not found; skipping solve_puzzle_task",
                    solve_job_id,
                    extra={
                        "event": "solve_task_missing_job",
                        "solve_job_id": solve_job_id,
                        "correlation_id": bound_cid,
                        "queue_name": "solver",
                    },
                )
                return {"status": "missing", "solve_job_id": solve_job_id}

            if job.is_terminal:
                logger.info(
                    "Skipping already-terminal SolveJob %s (status=%s)",
                    solve_job_id,
                    job.status,
                    extra={
                        "event": "solve_task_skipped_terminal",
                        "solve_job_id": solve_job_id,
                        "job_token": job.job_token,
                        "status": str(job.status),
                        "correlation_id": bound_cid,
                        "queue_name": "solver",
                    },
                )
                return {
                    "status": str(job.status),
                    "solve_job_id": solve_job_id,
                    "skipped": True,
                }

            job.status = SolveJob.Status.RUNNING
            job.started_at = timezone.now()
            job.save(update_fields=["status", "started_at"])
            puzzle = job.puzzle
            job_mode = job.mode
            job_token = job.job_token

        timeout_seconds = _get_solver_task_timeout_seconds()
        started = time.perf_counter()

        try:
            domain_puzzle = puzzle.to_domain_puzzle()
            solve_result = solve_puzzle(
                domain_puzzle,
                max_solutions=2,
                timeout_seconds=timeout_seconds,
            )
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)

            with transaction.atomic():
                if solve_result.status is SolveStatus.TIMEOUT:
                    job.status = SolveJob.Status.TIMEOUT
                    job.error_message = "Solver exceeded time budget."
                    job.duration_ms = duration_ms
                    job.finished_at = timezone.now()
                    job.save(
                        update_fields=[
                            "status",
                            "error_message",
                            "duration_ms",
                            "finished_at",
                        ]
                    )
                    if puzzle.solution_status == Puzzle.SolutionStatus.PENDING:
                        puzzle.solution_status = Puzzle.SolutionStatus.TIMEOUT
                        puzzle.save(update_fields=["solution_status", "updated_at"])
                else:
                    from puzzles.services.solver_service import apply_solve_outcome_to_puzzle

                    apply_solve_outcome_to_puzzle(
                        puzzle,
                        solve_result=solve_result,
                        include_steps=(job_mode == SolveJob.Mode.STEPS),
                    )
                    job.status = SolveJob.Status.SUCCEEDED
                    job.error_message = ""
                    job.duration_ms = duration_ms
                    job.finished_at = timezone.now()
                    job.save(
                        update_fields=[
                            "status",
                            "error_message",
                            "duration_ms",
                            "finished_at",
                        ]
                    )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            with transaction.atomic():
                job.status = SolveJob.Status.FAILED
                job.error_message = str(exc)[:500]
                job.duration_ms = duration_ms
                job.finished_at = timezone.now()
                job.save(
                    update_fields=[
                        "status",
                        "error_message",
                        "duration_ms",
                        "finished_at",
                    ]
                )
            logger.exception(
                "SolveJob %s failed with %s",
                solve_job_id,
                type(exc).__name__,
                extra={
                    "event": "solve_task_failed",
                    "solve_job_id": solve_job_id,
                    "job_token": job_token,
                    "puzzle_id": puzzle.pk,
                    "duration_ms": duration_ms,
                    "correlation_id": bound_cid,
                    "queue_name": "solver",
                },
            )
            return {
                "solve_job_id": solve_job_id,
                "status": str(job.status),
                "solution_status": str(puzzle.solution_status),
                "duration_ms": duration_ms,
            }

        if solve_result.status is SolveStatus.TIMEOUT:
            logger.warning(
                "SolveJob %s timed out after %.3f ms",
                solve_job_id,
                duration_ms,
                extra={
                    "event": "solve_task_timeout",
                    "solve_job_id": solve_job_id,
                    "job_token": job_token,
                    "puzzle_id": puzzle.pk,
                    "duration_ms": duration_ms,
                    "timeout_seconds": timeout_seconds,
                    "correlation_id": bound_cid,
                    "queue_name": "solver",
                },
            )
        else:
            logger.info(
                "Completed SolveJob %s with outcome %s in %.3f ms",
                solve_job_id,
                puzzle.solution_status,
                duration_ms,
                extra={
                    "event": "solve_task_succeeded",
                    "solve_job_id": solve_job_id,
                    "job_token": job_token,
                    "puzzle_id": puzzle.pk,
                    "mode": str(job_mode),
                    "solution_status": str(puzzle.solution_status),
                    "duration_ms": duration_ms,
                    "correlation_id": bound_cid,
                    "queue_name": "solver",
                },
            )

        return {
            "solve_job_id": solve_job_id,
            "status": str(job.status),
            "solution_status": str(puzzle.solution_status),
            "duration_ms": duration_ms,
        }
    finally:
        reset_correlation_id(cid_token)


@task(queue_name="generator")
def replenish_puzzle_pool_task(
    variant: str,
    difficulty: str,
    target_count: int,
) -> dict[str, object]:
    """Generate and persist unique Classic or Killer pool puzzles up to ``target_count``.

    Deduplicates generated puzzles against existing rows by ``canonical_hash``,
    persists each new pool puzzle with its verified solution and difficulty grade,
    and warms the Redis solution cache.

    Args:
        variant: Rule variant string (``"classic"`` or ``"killer"``).
        difficulty: Difficulty tier value from :class:`sudoku_engine.models.DifficultyTier`.
        target_count: Desired minimum number of pool puzzles for ``(variant, difficulty)``.

    Returns:
        A JSON-serializable summary dictionary with ``variant``, ``difficulty``,
        ``created``, ``total``, ``target``, and (when generating) ``duration_ms``.

    Raises:
        ValueError: If ``variant``, ``difficulty``, or ``target_count`` is invalid.
    """
    if not isinstance(variant, str):
        msg = f"Unsupported puzzle variant {variant!r}; expected 'classic' or 'killer'."
        raise ValueError(msg)
    try:
        puzzle_variant = PuzzleVariant(variant)
    except ValueError as exc:
        msg = f"Unsupported puzzle variant {variant!r}; expected 'classic' or 'killer'."
        raise ValueError(msg) from exc

    if not isinstance(difficulty, str):
        msg = f"Unsupported difficulty tier {difficulty!r}."
        raise ValueError(msg)
    try:
        difficulty_tier = DifficultyTier(difficulty)
    except ValueError as exc:
        msg = f"Unsupported difficulty tier {difficulty!r}."
        raise ValueError(msg) from exc

    if isinstance(target_count, bool) or not isinstance(target_count, int) or target_count < 0:
        msg = f"target_count must be a non-negative integer, got {target_count!r}."
        raise ValueError(msg)

    existing_count = Puzzle.objects.filter(
        variant=puzzle_variant.value,
        difficulty_tier=difficulty_tier.value,
        is_pool_puzzle=True,
    ).count()

    if existing_count >= target_count:
        logger.info(
            "Puzzle pool already stocked for %s/%s (%d/%d)",
            puzzle_variant.value,
            difficulty_tier.value,
            existing_count,
            target_count,
            extra={
                "event": "pool_replenish_already_stocked",
                "variant": puzzle_variant.value,
                "difficulty": difficulty_tier.value,
                "created_count": 0,
                "total": existing_count,
                "target": target_count,
                "queue_name": "generator",
            },
        )
        return {
            "variant": puzzle_variant.value,
            "difficulty": difficulty_tier.value,
            "created": 0,
            "total": existing_count,
            "target": target_count,
        }

    from puzzles.services.solver_service import (
        CachedSolvePayload,
        grid_to_string,
        set_cached_solution,
    )

    timeout_seconds = _get_generator_task_timeout_seconds()
    started = time.perf_counter()
    deadline = started + timeout_seconds
    needed = target_count - existing_count
    max_iterations = max(needed * 5, needed + 5)
    created = 0

    for _ in range(max_iterations):
        if created >= needed:
            break
        remaining_seconds = deadline - time.perf_counter()
        if remaining_seconds <= 0.0:
            break

        try:
            if puzzle_variant is PuzzleVariant.CLASSIC:
                generated = generate_classic_puzzle(
                    difficulty_tier,
                    timeout_seconds=remaining_seconds,
                )
            else:
                generated = generate_killer_puzzle(
                    difficulty_tier,
                    timeout_seconds=remaining_seconds,
                )
        except SolverTimeoutError:
            logger.warning(
                "Generator timed out replenishing %s/%s pool after creating %d/%d puzzle(s)",
                puzzle_variant.value,
                difficulty_tier.value,
                created,
                needed,
                extra={
                    "event": "pool_replenish_timeout",
                    "variant": puzzle_variant.value,
                    "difficulty": difficulty_tier.value,
                    "created_count": created,
                    "needed": needed,
                    "queue_name": "generator",
                },
            )
            break

        canonical_hash = generated.puzzle.canonical_hash()
        if Puzzle.objects.filter(canonical_hash=canonical_hash).exists():
            logger.debug(
                "Skipping duplicate generated %s/%s puzzle (%s)",
                puzzle_variant.value,
                difficulty_tier.value,
                canonical_hash[:12],
            )
            continue

        solution_str = grid_to_string(generated.solution)
        puzzle = Puzzle.from_domain_puzzle(generated.puzzle, is_pool_puzzle=True)
        puzzle.solution = solution_str
        puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
        puzzle.difficulty_tier = generated.report.tier.value
        puzzle.difficulty_score = generated.report.score
        puzzle.save()

        payload = CachedSolvePayload(
            canonical_hash=puzzle.canonical_hash,
            solution=puzzle.solution,
            second_solution=None,
            solution_status=str(puzzle.solution_status),
            difficulty_tier=puzzle.difficulty_tier,
            difficulty_score=puzzle.difficulty_score,
            steps_json=[],
        )
        set_cached_solution(payload)
        created += 1

    total_count = existing_count + created
    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
    logger.info(
        "Replenished %s/%s puzzle pool: created=%d total=%d target=%d duration_ms=%.3f",
        puzzle_variant.value,
        difficulty_tier.value,
        created,
        total_count,
        target_count,
        duration_ms,
        extra={
            "event": "pool_replenished",
            "variant": puzzle_variant.value,
            "difficulty": difficulty_tier.value,
            "created_count": created,
            "total": total_count,
            "target": target_count,
            "duration_ms": duration_ms,
            "queue_name": "generator",
        },
    )
    return {
        "variant": puzzle_variant.value,
        "difficulty": difficulty_tier.value,
        "created": created,
        "total": total_count,
        "target": target_count,
        "duration_ms": duration_ms,
    }


def _generate_unique_daily_puzzle(
    puzzle_variant: PuzzleVariant,
    *,
    deadline: float,
    max_attempts: int = 5,
) -> Puzzle | None:
    """Generate and persist a unique solved puzzle for a daily challenge slot.

    Args:
        puzzle_variant: Rule variant (Classic or Killer) to generate.
        deadline: Monotonic perf_counter deadline bounding generator work.
        max_attempts: Maximum generation retries if duplicate hashes occur.

    Returns:
        Persisted :class:`puzzles.models.Puzzle` instance, or ``None`` if the
        generator time budget is exhausted before a unique puzzle is produced.
    """
    from puzzles.services.solver_service import grid_to_string

    for _ in range(max_attempts):
        remaining_seconds = deadline - time.perf_counter()
        if remaining_seconds <= 0.0:
            return None

        try:
            if puzzle_variant is PuzzleVariant.CLASSIC:
                generated = generate_classic_puzzle(
                    DifficultyTier.EASY,
                    timeout_seconds=remaining_seconds,
                )
            else:
                generated = generate_killer_puzzle(
                    DifficultyTier.EASY,
                    timeout_seconds=remaining_seconds,
                )
        except SolverTimeoutError:
            logger.warning(
                "Generator timed out creating daily %s puzzle",
                puzzle_variant.value,
                extra={
                    "event": "daily_challenge_generation_timeout",
                    "variant": puzzle_variant.value,
                    "queue_name": "generator",
                },
            )
            return None

        canonical_hash = generated.puzzle.canonical_hash()
        if Puzzle.objects.filter(canonical_hash=canonical_hash).exists():
            continue

        puzzle = Puzzle.from_domain_puzzle(generated.puzzle, is_pool_puzzle=False)
        puzzle.solution = grid_to_string(generated.solution)
        puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
        puzzle.difficulty_tier = generated.report.tier.value
        puzzle.difficulty_score = generated.report.score
        puzzle.save()
        return puzzle

    return None


@task(queue_name="generator")
def generate_daily_challenges_task(
    days_ahead: int = 7,
    start_date_iso: str | None = None,
) -> dict[str, object]:
    """Idempotently schedule Classic and Killer daily challenges for upcoming UTC days.

    For each day in ``[start_date .. start_date + days_ahead - 1]`` and each
    variant (``classic``, ``killer``), skips slots that already have a
    :class:`puzzles.models.DailyChallenge`, otherwise selects an unused pool
    puzzle or generates a fresh unique puzzle, persists the challenge, and
    warms the Redis solution cache.

    Args:
        days_ahead: Positive integer number of consecutive days to populate.
        start_date_iso: Optional ISO-8601 start date (``YYYY-MM-DD``). Defaults
            to the current UTC date when omitted.

    Returns:
        A JSON-serializable summary dictionary containing ``created``,
        ``skipped``, ``days_ahead``, and ``start_date``.

    Raises:
        ValueError: If ``days_ahead`` is not an integer >= 1 or
            ``start_date_iso`` is not a valid ``YYYY-MM-DD`` ISO date string.
    """
    if isinstance(days_ahead, bool) or not isinstance(days_ahead, int) or days_ahead < 1:
        msg = f"days_ahead must be an integer >= 1, got {days_ahead!r}."
        raise ValueError(msg)

    if start_date_iso is None:
        start_date = timezone.now().date()
    else:
        if not isinstance(start_date_iso, str):
            msg = f"start_date_iso must be a YYYY-MM-DD string, got {start_date_iso!r}."
            raise ValueError(msg)
        try:
            start_date = datetime.date.fromisoformat(start_date_iso)
        except ValueError as exc:
            msg = f"Invalid start_date_iso {start_date_iso!r}; expected YYYY-MM-DD."
            raise ValueError(msg) from exc

    from puzzles.services.solver_service import CachedSolvePayload, set_cached_solution

    timeout_seconds = _get_generator_task_timeout_seconds()
    started = time.perf_counter()
    deadline = started + timeout_seconds
    created_count = 0
    skipped_count = 0

    for offset in range(days_ahead):
        challenge_day = start_date + datetime.timedelta(days=offset)
        for puzzle_variant in (PuzzleVariant.CLASSIC, PuzzleVariant.KILLER):
            variant_str = puzzle_variant.value
            if DailyChallenge.objects.filter(
                challenge_date=challenge_day,
                variant=variant_str,
            ).exists():
                skipped_count += 1
                continue

            chosen_puzzle = (
                Puzzle.objects.filter(
                    variant=variant_str,
                    is_pool_puzzle=True,
                    solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
                    daily_challenges__isnull=True,
                )
                .order_by("created_at", "pk")
                .first()
            )

            if chosen_puzzle is None:
                chosen_puzzle = _generate_unique_daily_puzzle(
                    puzzle_variant,
                    deadline=deadline,
                )
                if chosen_puzzle is None:
                    continue

            with transaction.atomic():
                _challenge, was_created = DailyChallenge.objects.get_or_create(
                    challenge_date=challenge_day,
                    variant=variant_str,
                    defaults={"puzzle": chosen_puzzle},
                )

            if not was_created:
                skipped_count += 1
                continue

            if chosen_puzzle.solution is not None:
                payload = CachedSolvePayload(
                    canonical_hash=chosen_puzzle.canonical_hash,
                    solution=chosen_puzzle.solution,
                    second_solution=chosen_puzzle.second_solution,
                    solution_status=str(chosen_puzzle.solution_status),
                    difficulty_tier=chosen_puzzle.difficulty_tier,
                    difficulty_score=chosen_puzzle.difficulty_score,
                    steps_json=list(chosen_puzzle.steps_json or []),
                )
                set_cached_solution(payload)

            created_count += 1

    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
    logger.info(
        "Generated daily challenges: created=%d skipped=%d start_date=%s days_ahead=%d",
        created_count,
        skipped_count,
        start_date.isoformat(),
        days_ahead,
        extra={
            "event": "daily_challenges_generated",
            "created_count": created_count,
            "skipped_count": skipped_count,
            "days_ahead": days_ahead,
            "start_date": start_date.isoformat(),
            "duration_ms": duration_ms,
            "queue_name": "generator",
        },
    )
    return {
        "created": created_count,
        "skipped": skipped_count,
        "days_ahead": days_ahead,
        "start_date": start_date.isoformat(),
    }


@task(queue_name="default")
def send_account_email_task(
    subject: str,
    body: str,
    recipient_email: str,
) -> dict[str, str]:
    """Send a plain-text transactional account email in the background.

    Args:
        subject: Single-line email subject.
        body: Plain-text email message body.
        recipient_email: Destination email address.

    Returns:
        A JSON-serializable summary containing ``status`` and ``recipient_domain``.

    Raises:
        ValueError: If ``subject``, ``body``, or ``recipient_email`` is empty.
    """
    if not isinstance(subject, str) or not subject.strip():
        msg = "subject must be a non-empty string."
        raise ValueError(msg)
    if not isinstance(body, str) or not body.strip():
        msg = "body must be a non-empty string."
        raise ValueError(msg)
    if not isinstance(recipient_email, str) or not recipient_email.strip():
        msg = "recipient_email must be a non-empty string."
        raise ValueError(msg)

    cleaned_email = recipient_email.strip()
    recipient_domain = (
        cleaned_email.rsplit("@", 1)[-1].lower() if "@" in cleaned_email else "unknown"
    )
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@sudoku-solver.local")

    send_mail(
        subject=subject.strip(),
        message=body,
        from_email=from_email,
        recipient_list=[cleaned_email],
        fail_silently=False,
    )

    logger.info(
        "Dispatched account transactional email to domain %s",
        recipient_domain,
        extra={
            "event": "account_email_sent",
            "recipient_domain": recipient_domain,
            "queue_name": "default",
        },
    )
    return {
        "status": "sent",
        "recipient_domain": recipient_domain,
    }


@task(queue_name="ocr")
def process_ocr_import_task(
    ocr_job_id: int,
    temp_image_path: str,
    correlation_id: str | None = None,
) -> dict[str, object]:
    """Run background OCR extraction for an ``OCRImportJob`` and purge the temp file.

    Transitions the ``OCRImportJob`` from ``pending`` to ``running`` under a
    short ``select_for_update()`` transaction, extracts the 81-cell grid and
    per-cell confidence scores via :func:`extract_sudoku_from_image`, persists
    the outcome, and unconditionally deletes ``temp_image_path`` in a ``finally``
    block even on crashes or missing/terminal jobs.

    Args:
        ocr_job_id: Primary key of the :class:`puzzles.models.OCRImportJob` row.
        temp_image_path: Filesystem path to the staged EXIF-stripped image.
        correlation_id: Optional request correlation ID propagated from the
            uploading web request for end-to-end log tracing.

    Returns:
        JSON-serializable summary dictionary describing the OCR task outcome.
    """
    bound_cid, cid_token = _bind_task_correlation_id(correlation_id)
    image_path = Path(temp_image_path)
    try:
        with transaction.atomic():
            job = OCRImportJob.objects.select_for_update().filter(pk=ocr_job_id).first()
            if job is None:
                logger.warning(
                    "OCRImportJob %s not found; skipping process_ocr_import_task",
                    ocr_job_id,
                    extra={
                        "event": "ocr_task_missing_job",
                        "ocr_job_id": ocr_job_id,
                        "correlation_id": bound_cid,
                        "queue_name": "ocr",
                    },
                )
                return {"status": "missing", "ocr_job_id": ocr_job_id}

            if job.is_terminal:
                logger.info(
                    "Skipping already-terminal OCRImportJob %s (status=%s)",
                    ocr_job_id,
                    job.status,
                    extra={
                        "event": "ocr_task_skipped_terminal",
                        "ocr_job_id": ocr_job_id,
                        "job_token": job.job_token,
                        "status": str(job.status),
                        "correlation_id": bound_cid,
                        "queue_name": "ocr",
                    },
                )
                return {
                    "status": str(job.status),
                    "ocr_job_id": ocr_job_id,
                    "skipped": True,
                }

            job.status = OCRImportJob.Status.RUNNING
            job.started_at = timezone.now()
            job.save(update_fields=["status", "started_at"])
            job_token = job.job_token

        started = time.perf_counter()
        try:
            extraction = extract_sudoku_from_image(image_path)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)

            with transaction.atomic():
                job.status = OCRImportJob.Status.SUCCEEDED
                job.extracted_grid = extraction.grid
                job.confidences_json = [round(score, 4) for score in extraction.confidences]
                job.error_message = ""
                job.duration_ms = duration_ms
                job.finished_at = timezone.now()
                job.save(
                    update_fields=[
                        "status",
                        "extracted_grid",
                        "confidences_json",
                        "error_message",
                        "duration_ms",
                        "finished_at",
                    ]
                )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            with transaction.atomic():
                job.status = OCRImportJob.Status.FAILED
                job.error_message = str(exc)[:500]
                job.duration_ms = duration_ms
                job.finished_at = timezone.now()
                job.save(
                    update_fields=[
                        "status",
                        "error_message",
                        "duration_ms",
                        "finished_at",
                    ]
                )
            logger.exception(
                "OCRImportJob %s failed with %s",
                ocr_job_id,
                type(exc).__name__,
                extra={
                    "event": "ocr_task_failed",
                    "ocr_job_id": ocr_job_id,
                    "job_token": job_token,
                    "duration_ms": duration_ms,
                    "correlation_id": bound_cid,
                    "queue_name": "ocr",
                },
            )
            return {
                "ocr_job_id": ocr_job_id,
                "status": str(job.status),
                "duration_ms": duration_ms,
            }

        logger.info(
            "Completed OCRImportJob %s in %.3f ms (%d low-confidence cells)",
            ocr_job_id,
            duration_ms,
            len(extraction.low_confidence_cells),
            extra={
                "event": "ocr_task_succeeded",
                "ocr_job_id": ocr_job_id,
                "job_token": job_token,
                "low_confidence_count": len(extraction.low_confidence_cells),
                "duration_ms": duration_ms,
                "correlation_id": bound_cid,
                "queue_name": "ocr",
            },
        )
        return {
            "ocr_job_id": ocr_job_id,
            "status": str(job.status),
            "low_confidence_count": len(extraction.low_confidence_cells),
            "duration_ms": duration_ms,
        }
    finally:
        image_path.unlink(missing_ok=True)
        reset_correlation_id(cid_token)
