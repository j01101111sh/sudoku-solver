"""Views for the puzzles application using Django 6.0 Template Partials."""

from __future__ import annotations

import json
import logging
import secrets
from datetime import UTC, date, datetime
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.views.decorators.http import require_GET, require_POST

from accounts.views import compute_daily_streaks
from puzzles.models import (
    DailyChallenge,
    OCRImportJob,
    Puzzle,
    SavedPuzzle,
    SolveAttempt,
    SolveJob,
)
from puzzles.presets import get_sample_presets
from puzzles.services.guards import parse_and_validate_puzzle_request
from puzzles.services.ocr_service import (
    OCRValidationError,
    compute_low_confidence_cells,
    get_max_ocr_image_bytes,
    stage_validated_ocr_image,
)
from puzzles.services.rate_limit import (
    DEFAULT_MAX_CONCURRENT_JOBS,
    RateLimitDecision,
    acquire_concurrent_job_slot,
    build_rate_limited_response,
    check_rate_limit,
    get_client_identifier,
    release_concurrent_job_slot,
)
from puzzles.services.solver_service import (
    CachedSolvePayload,
    get_or_create_puzzle,
    grid_to_string,
    serialize_solve_steps,
    solve_or_enqueue,
)
from puzzles.tasks import (
    enqueue_on_commit,
    generate_token,
    process_ocr_import_task,
    replenish_puzzle_pool_task,
)
from sudoku_engine.combinations import get_cage_combinations
from sudoku_engine.exceptions import PuzzleValidationError, SolverTimeoutError
from sudoku_engine.generator import generate_classic_puzzle, generate_killer_puzzle
from sudoku_engine.io import (
    MAX_IMPORT_TEXT_BYTES,
    export_classic_string,
    export_killer_json,
    parse_puzzle_text,
)
from sudoku_engine.logical_solver import get_next_hint, solve_logically
from sudoku_engine.models import (
    CELL_COUNT,
    DifficultyTier,
    PuzzleVariant,
    SolveStatus,
    SolveStep,
    SudokuPuzzle,
)
from sudoku_engine.solver import is_valid_solution, solve_puzzle

logger = logging.getLogger(__name__)

_PLATFORM_FEATURES: tuple[str, ...] = (
    "Python 3.15 & Django 6.0",
    "Native CSP Middleware & Nonces",
    "Django 6.0 Template Partials",
    "Django 6.0 Background Tasks",
    "TypeScript 7.0 & Tailwind CSS v4",
)

_VARIANT_METADATA: tuple[dict[str, str], ...] = (
    {
        "value": Puzzle.Variant.CLASSIC,
        "label": "Classic Sudoku",
        "description": "Standard 9x9 grid with row, column, and 3x3 box uniqueness.",
    },
    {
        "value": Puzzle.Variant.KILLER,
        "label": "Killer Sudoku",
        "description": "9x9 grid with arithmetic sum cages and distinct digits per cage.",
    },
)

_STATUS_BADGE_LABELS: dict[str, str] = {
    Puzzle.SolutionStatus.SOLVED_UNIQUE: "Unique Solution",
    Puzzle.SolutionStatus.SOLVED_MULTIPLE: "Multiple Solutions Found",
    Puzzle.SolutionStatus.UNSOLVABLE: "Unsolvable",
    Puzzle.SolutionStatus.TIMEOUT: "Timeout",
    Puzzle.SolutionStatus.PENDING: "Pending",
}

_DIGITS: tuple[int, ...] = tuple(range(1, 10))
_BOARD_ROWS: tuple[tuple[dict[str, int], ...], ...] = tuple(
    tuple(
        {
            "index": row * 9 + col,
            "row": row,
            "col": col,
            "row_label": row + 1,
            "col_label": col + 1,
        }
        for col in range(9)
    )
    for row in range(9)
)


def _is_partial_request(request: HttpRequest) -> bool:
    """Return whether ``request`` expects a Django Template Partial fragment.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        ``True`` when the ``X-Partial-Request`` header equals ``"true"``
        (case-insensitive).
    """
    return request.headers.get("X-Partial-Request", "").strip().lower() == "true"


def _build_bad_request_response(
    request: HttpRequest,
    *,
    error_code: str,
    detail: str,
) -> HttpResponse:
    """Build a CSP-safe HTML partial alert or JSON 400 error response.

    Args:
        request: Incoming Django HTTP request.
        error_code: Stable machine-readable error code.
        detail: Human-readable explanation of the invalid parameter.

    Returns:
        HTTP 400 :class:`HttpResponse` or :class:`JsonResponse`.
    """
    if _is_partial_request(request):
        html = (
            '<div role="alert" data-puzzle-error-banner '
            f'data-error-code="{escape(error_code)}" '
            'class="rounded-xl border border-rose-200 bg-rose-50 p-4 text-rose-900 '
            'shadow-xs dark:border-rose-800/80 dark:bg-rose-950/60 dark:text-rose-100">'
            f'<p class="text-sm font-semibold">{escape(detail)}</p>'
            "</div>"
        )
        return HttpResponse(html, status=400, content_type="text/html; charset=utf-8")
    return JsonResponse({"error": error_code, "detail": detail}, status=400)


def _build_solve_result_context(
    *,
    payload: CachedSolvePayload | None,
    source: str,
    puzzle_slug: str,
    status_override: str | None = None,
    badge_override: str | None = None,
    error_message: str = "",
) -> dict[str, Any]:
    """Assemble template context for the ``solve_result`` partial.

    Args:
        payload: Optional resolved :class:`CachedSolvePayload`.
        source: Resolution path (``"cache"``, ``"database"``, ``"sync"``, or ``"async"``).
        puzzle_slug: Canonical puzzle slug string.
        status_override: Optional override for ``solution_status`` (e.g. failed async jobs).
        badge_override: Optional override for the human-readable status badge text.
        error_message: Optional error description for failed or timed-out jobs.

    Returns:
        Context dictionary consumed by ``puzzles/workspace.html#solve_result``.
    """
    solution_status = (
        status_override
        if status_override is not None
        else (payload.solution_status if payload is not None else Puzzle.SolutionStatus.PENDING)
    )
    status_badge = (
        badge_override
        if badge_override is not None
        else _STATUS_BADGE_LABELS.get(solution_status, "Unknown Status")
    )
    solution = payload.solution if payload is not None else None
    second_solution = payload.second_solution if payload is not None else None
    difficulty_tier = payload.difficulty_tier if payload is not None else None
    difficulty_score = payload.difficulty_score if payload is not None else None
    steps_json = payload.steps_json if payload is not None else []

    solve_payload: dict[str, object] = {
        "solution_status": solution_status,
        "status_badge": status_badge,
        "solution": solution,
        "second_solution": second_solution,
        "difficulty_tier": difficulty_tier,
        "difficulty_score": difficulty_score,
        "source": source,
        "puzzle_slug": puzzle_slug,
        "steps": steps_json,
        "error_message": error_message,
    }

    return {
        "has_solve_result": True,
        "is_error": bool(error_message),
        "error_message": error_message,
        "status_badge": status_badge,
        "solution_status": solution_status,
        "solution": solution,
        "second_solution": second_solution,
        "difficulty_tier": difficulty_tier,
        "difficulty_score": difficulty_score,
        "source": source,
        "puzzle_slug": puzzle_slug,
        "steps_json": steps_json,
        "step_count": len(steps_json),
        "solve_payload": solve_payload,
    }


def _build_nudge_summary(step: SolveStep, technique_label: str) -> str:
    """Create a Level 1 progressive hint nudge without spoiling the final digit.

    Args:
        step: Immutable logical deduction step returned by :func:`get_next_hint`.
        technique_label: Human-formatted technique name.

    Returns:
        Short guiding sentence referencing the technique and target region or cage.
    """
    if step.highlight_cages:
        cage_numbers = ", ".join(f"#{idx + 1}" for idx in step.highlight_cages[:4])
        return f"Try {technique_label} focusing on Killer cage(s) {cage_numbers}."
    if step.highlight_cells:
        cell_labels = ", ".join(coord.label for coord in step.highlight_cells[:4])
        return f"Look closely at {cell_labels} using {technique_label}."
    if step.placements:
        target = step.placements[0].coord.label
        return f"Inspect cell {target} — {technique_label} applies there."
    if step.eliminations:
        target = step.eliminations[0].coord.label
        return f"Inspect candidates around {target} using {technique_label}."
    return f"Apply {technique_label} to make the next logical deduction."


def _parse_digit_csv(raw_value: str, *, field_name: str) -> tuple[int, ...]:
    """Parse a comma-separated string of Sudoku digits (1..9) into a sorted tuple.

    Args:
        raw_value: Query-parameter string such as ``"1,2,3"`` or ``""``.
        field_name: Parameter name used in validation error messages.

    Returns:
        Deduplicated ascending tuple of integer digits.

    Raises:
        ValueError: If any token is not an integer between 1 and 9.
    """
    tokens = [token.strip() for token in raw_value.split(",") if token.strip()]
    parsed: set[int] = set()
    for token in tokens:
        try:
            digit = int(token)
        except ValueError as exc:
            msg = f"Invalid digit {token!r} in '{field_name}'; expected integers 1 through 9."
            raise ValueError(msg) from exc
        if not (1 <= digit <= 9):
            msg = f"Digit {digit} in '{field_name}' must be between 1 and 9."
            raise ValueError(msg)
        parsed.add(digit)
    return tuple(sorted(parsed))


def _evaluate_killer_combinations(
    *,
    raw_size: str,
    raw_sum: str,
    raw_include: str,
    raw_exclude: str,
) -> dict[str, Any]:
    """Parse and evaluate Killer cage combination query inputs safely.

    Args:
        raw_size: Raw cage size string (expected integer ``1..9``).
        raw_sum: Raw target sum string (expected integer ``1..45``).
        raw_include: Comma-separated required digits string.
        raw_exclude: Comma-separated excluded digits string.

    Returns:
        Context dictionary for ``killer_combinations.html`` and its
        ``combination_list`` partial, containing either matching combinations or
        a clean ``combo_error`` message.
    """
    combo_error: str | None = None
    combinations: tuple[tuple[int, ...], ...] = ()
    include_digits: tuple[int, ...] = ()
    exclude_digits: tuple[int, ...] = ()
    size_value: int | str = raw_size
    sum_value: int | str = raw_sum

    try:
        parsed_size = int(raw_size)
        size_value = parsed_size
    except ValueError:
        combo_error = "Cage size must be a whole number between 1 and 9."

    if combo_error is None:
        try:
            parsed_sum = int(raw_sum)
            sum_value = parsed_sum
        except ValueError:
            combo_error = "Target sum must be a whole number between 1 and 45."

    if combo_error is None:
        try:
            include_digits = _parse_digit_csv(raw_include, field_name="include")
            exclude_digits = _parse_digit_csv(raw_exclude, field_name="exclude")
            combinations = get_cage_combinations(
                int(size_value),
                int(sum_value),
                include=include_digits,
                exclude=exclude_digits,
            )
        except ValueError as exc:
            combo_error = str(exc)

    return {
        "digits": _DIGITS,
        "combo_size": size_value,
        "combo_sum": sum_value,
        "combo_include": include_digits,
        "combo_exclude": exclude_digits,
        "combo_include_raw": ",".join(str(d) for d in include_digits)
        if combo_error is None
        else raw_include,
        "combo_exclude_raw": ",".join(str(d) for d in exclude_digits)
        if combo_error is None
        else raw_exclude,
        "combinations": combinations,
        "combination_count": len(combinations),
        "combo_error": combo_error,
    }


@require_GET
def home(request: HttpRequest) -> HttpResponse:
    """Render the platform status landing page or its ``status_card`` partial.

    When the request contains ``X-Partial-Request: true``, renders only the
    ``status_card`` inline partial from ``puzzles/home.html`` using Django 6.0's
    native ``template.html#partial_name`` syntax.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        Full HTML document response or the rendered ``status_card`` HTML fragment.
    """
    default_tasks = getattr(settings, "TASKS", {}).get("default", {})
    backend_path = str(default_tasks.get("BACKEND", "unknown"))
    queues = list(default_tasks.get("QUEUES", []))

    is_partial = _is_partial_request(request)
    template_name = "puzzles/home.html#status_card" if is_partial else "puzzles/home.html"

    context = {
        "checked_at": datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "request_token": generate_token(8),
        "task_backend": backend_path.rsplit(".", 1)[-1],
        "queues": queues,
        "features": _PLATFORM_FEATURES,
    }
    logger.debug(
        "Rendering home view",
        extra={"event": "puzzles_home_render", "is_partial": is_partial},
    )
    return render(request, template_name, context)


@require_GET
def workspace(request: HttpRequest) -> HttpResponse:
    """Render the interactive Classic & Killer Sudoku solver workspace shell.

    Provides curated sample presets serialized safely via ``json_script``,
    variant metadata, semantic 9x9 grid scaffolding, and a default Killer
    combination lookup for ``size=2, sum=3``.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        Full HTML document response for ``puzzles/workspace.html``.
    """
    presets = get_sample_presets()
    combo_context = _evaluate_killer_combinations(
        raw_size="2",
        raw_sum="3",
        raw_include="",
        raw_exclude="",
    )
    context: dict[str, Any] = {
        "presets": presets,
        "presets_json": json.dumps(presets),
        "variants": _VARIANT_METADATA,
        "board_rows": _BOARD_ROWS,
        "has_solve_result": False,
        "hint_requested": False,
        **combo_context,
    }
    logger.debug(
        "Rendering solver workspace",
        extra={"event": "puzzles_workspace_render", "preset_count": len(presets)},
    )
    return render(request, "puzzles/workspace.html", context)


@require_POST
def solve_view(request: HttpRequest) -> HttpResponse:
    """Solve a submitted Classic or Killer puzzle synchronously or asynchronously.

    Enforces sliding-window rate limits, request payload size/validation guards,
    and concurrent background job caps. Returns a Django 6.0 Template Partial
    (``#solve_result`` with HTTP 200 on immediate resolution, or ``#job_pending``
    with HTTP 202 when queued for background execution).

    Args:
        request: Incoming HTTP POST request carrying a JSON puzzle payload.

    Returns:
        Rendered HTML partial fragment or an HTTP 400/413/429 error response.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    parsed, error_response = parse_and_validate_puzzle_request(request)
    if error_response is not None:
        return error_response
    if parsed is None:
        return _build_bad_request_response(
            request,
            error_code="invalid_payload",
            detail="Puzzle payload failed validation.",
        )

    raw_mode = parsed.raw_data.get("mode", SolveJob.Mode.SOLVE)
    mode = str(raw_mode).strip().lower() if raw_mode is not None else SolveJob.Mode.SOLVE
    if mode not in set(SolveJob.Mode.values):
        return _build_bad_request_response(
            request,
            error_code="invalid_mode",
            detail=f"Unsupported solve mode {raw_mode!r}.",
        )

    force_async = bool(parsed.raw_data.get("force_async", False))
    if force_async:
        async_decision = check_rate_limit("async_job", client_id)
        if not async_decision.allowed:
            return build_rate_limited_response(request, async_decision)

    created_by = request.user if request.user.is_authenticated else None
    dispatch = solve_or_enqueue(
        parsed.puzzle,
        mode=mode,
        force_async=force_async,
        created_by=created_by,
    )

    if dispatch.source == "async" and dispatch.solve_job is not None:
        job = dispatch.solve_job
        slot_acquired = acquire_concurrent_job_slot(client_id, job.job_token)
        if not slot_acquired:
            job.status = SolveJob.Status.FAILED
            job.error_message = "Concurrent background job limit exceeded."
            job.save(update_fields=["status", "error_message"])
            raw_max = getattr(settings, "MAX_CONCURRENT_JOBS", DEFAULT_MAX_CONCURRENT_JOBS)
            max_jobs = raw_max if isinstance(raw_max, int) else DEFAULT_MAX_CONCURRENT_JOBS
            cap_decision = RateLimitDecision(
                allowed=False,
                remaining=0,
                limit=max_jobs,
                retry_after_seconds=5,
                current_count=max_jobs,
            )
            return build_rate_limited_response(
                request,
                cap_decision,
                detail=(
                    "Too many concurrent background solve jobs. "
                    "Please wait for an active job to finish."
                ),
            )

        poll_url = reverse("puzzles:job_status", kwargs={"job_token": job.job_token})
        pending_context: dict[str, Any] = {
            "job": job,
            "job_token": job.job_token,
            "job_status": job.status,
            "poll_url": poll_url,
            "puzzle_slug": dispatch.puzzle.slug,
        }
        logger.info(
            "Returning async pending partial for solve job",
            extra={
                "event": "solve_view_async_pending",
                "job_token": job.job_token,
                "mode": mode,
            },
        )
        return render(request, "puzzles/workspace.html#job_pending", pending_context, status=202)

    result_context = _build_solve_result_context(
        payload=dispatch.cached_payload,
        source=dispatch.source,
        puzzle_slug=dispatch.puzzle.slug,
    )
    return render(request, "puzzles/workspace.html#solve_result", result_context, status=200)


@require_GET
def job_status_view(request: HttpRequest, job_token: str) -> HttpResponse:
    """Poll the status of a background ``SolveJob`` and return the matching partial.

    Returns ``#job_pending`` while the job is queued or running. Once terminal,
    releases the caller's concurrent job slot and returns ``#solve_result`` with
    the solved board payload or a structured error alert.

    Args:
        request: Incoming HTTP GET polling request.
        job_token: Cryptographic token identifying the :class:`SolveJob`.

    Returns:
        Rendered HTML partial fragment (HTTP 200) or HTTP 404 if not found.
    """
    job = SolveJob.objects.select_related("puzzle").filter(job_token=job_token).first()
    if job is None:
        return HttpResponse("Solve job not found.", status=404, content_type="text/plain")

    if not job.is_terminal:
        poll_url = reverse("puzzles:job_status", kwargs={"job_token": job.job_token})
        pending_context: dict[str, Any] = {
            "job": job,
            "job_token": job.job_token,
            "job_status": job.status,
            "poll_url": poll_url,
            "puzzle_slug": job.puzzle.slug,
        }
        return render(request, "puzzles/workspace.html#job_pending", pending_context, status=200)

    release_concurrent_job_slot(get_client_identifier(request), job.job_token)

    if job.status in (SolveJob.Status.FAILED, SolveJob.Status.TIMEOUT):
        is_timeout = job.status == SolveJob.Status.TIMEOUT
        fallback_message = (
            "The solver timed out before completing this puzzle."
            if is_timeout
            else "The background solve job encountered an error."
        )
        error_context = _build_solve_result_context(
            payload=None,
            source="async",
            puzzle_slug=job.puzzle.slug,
            status_override=Puzzle.SolutionStatus.TIMEOUT if is_timeout else "failed",
            badge_override="Timeout" if is_timeout else "Solve Failed",
            error_message=job.error_message or fallback_message,
        )
        return render(request, "puzzles/workspace.html#solve_result", error_context, status=200)

    payload = CachedSolvePayload.from_puzzle(job.puzzle)
    result_context = _build_solve_result_context(
        payload=payload,
        source="async",
        puzzle_slug=job.puzzle.slug,
    )
    return render(request, "puzzles/workspace.html#solve_result", result_context, status=200)


@require_POST
def hint_view(request: HttpRequest) -> HttpResponse:
    """Compute a single progressive hint or full logical walkthrough partial.

    Accepts ``hint_mode="next"`` (default) for a 3-level progressive hint
    (``#hint_panel``) or ``hint_mode="walkthrough"`` for a complete step-by-step
    logical trace (``#walkthrough_panel``).

    Args:
        request: Incoming HTTP POST request carrying a JSON puzzle payload.

    Returns:
        Rendered HTML partial fragment or an HTTP 400/413/429 error response.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    parsed, error_response = parse_and_validate_puzzle_request(request)
    if error_response is not None:
        return error_response
    if parsed is None:
        return _build_bad_request_response(
            request,
            error_code="invalid_payload",
            detail="Puzzle payload failed validation.",
        )

    raw_hint_mode = parsed.raw_data.get("hint_mode", "next")
    hint_mode = str(raw_hint_mode).strip().lower() if raw_hint_mode is not None else "next"
    if hint_mode not in {"next", "walkthrough"}:
        return _build_bad_request_response(
            request,
            error_code="invalid_hint_mode",
            detail=f"Unsupported hint_mode {raw_hint_mode!r}; expected 'next' or 'walkthrough'.",
        )

    if hint_mode == "walkthrough":
        logical_result = solve_logically(
            parsed.puzzle,
            allow_fallback=True,
            timeout_seconds=3.0,
        )
        serialized_steps = serialize_solve_steps(logical_result.steps)
        walkthrough_context: dict[str, Any] = {
            "walkthrough_steps": serialized_steps,
            "step_count": len(serialized_steps),
            "walkthrough_solved": logical_result.solved,
            "used_backtracking": logical_result.used_backtracking,
            "elapsed_ms": round(logical_result.elapsed_ms, 1),
        }
        return render(
            request,
            "puzzles/workspace.html#walkthrough_panel",
            walkthrough_context,
            status=200,
        )

    if all(digit != 0 for digit in parsed.puzzle.grid):
        solved_hint_context: dict[str, Any] = {
            "hint_requested": True,
            "already_solved": True,
            "hint_available": False,
            "hint_step": None,
            "no_hint_reason": "",
        }
        return render(
            request,
            "puzzles/workspace.html#hint_panel",
            solved_hint_context,
            status=200,
        )

    step = get_next_hint(parsed.puzzle, allow_fallback=True, timeout_seconds=2.0)
    if step is None:
        empty_hint_context: dict[str, Any] = {
            "hint_requested": True,
            "already_solved": False,
            "hint_available": False,
            "hint_step": None,
            "no_hint_reason": (
                "No logical deduction could be found for the current board state. "
                "Check for conflicting digits or impossible cage sums."
            ),
        }
        return render(
            request,
            "puzzles/workspace.html#hint_panel",
            empty_hint_context,
            status=200,
        )

    serialized_step = serialize_solve_steps([step])[0]
    technique_label = step.technique.value.replace("_", " ").title()
    hint_context: dict[str, Any] = {
        "hint_requested": True,
        "already_solved": False,
        "hint_available": True,
        "technique_name": step.technique.value,
        "technique_label": technique_label,
        "difficulty_weight": step.difficulty_weight,
        "nudge_summary": _build_nudge_summary(step, technique_label),
        "explanation": step.explanation,
        "placements": serialized_step["placements"],
        "eliminations": serialized_step["eliminations"],
        "hint_step": serialized_step,
    }
    return render(request, "puzzles/workspace.html#hint_panel", hint_context, status=200)


@require_GET
def killer_combinations_view(request: HttpRequest) -> HttpResponse:
    """Render the Killer Sudoku cage combination calculator or its partial table.

    Accepts ``size`` (1..9, default 2), ``sum`` (1..45, default 3), ``include``
    (comma-separated digits), and ``exclude`` (comma-separated digits) as query
    parameters. Gracefully reports validation errors inline instead of raising.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        Full HTML document response or the ``combination_list`` partial fragment
        when ``X-Partial-Request: true`` is supplied.
    """
    raw_size = request.GET.get("size", "2").strip() or "2"
    raw_sum = request.GET.get("sum", "3").strip() or "3"
    raw_include = request.GET.get("include", "").strip()
    raw_exclude = request.GET.get("exclude", "").strip()

    context = _evaluate_killer_combinations(
        raw_size=raw_size,
        raw_sum=raw_sum,
        raw_include=raw_include,
        raw_exclude=raw_exclude,
    )
    is_partial = _is_partial_request(request)
    template_name = (
        "puzzles/killer_combinations.html#combination_list"
        if is_partial
        else "puzzles/killer_combinations.html"
    )
    return render(request, template_name, context)


# ---------------------------------------------------------------------------
# Epic 5: Play Mode, Import/Export, Shareable Permalinks, Print & Daily Hub
# ---------------------------------------------------------------------------

_PLAY_DIFFICULTY_TIERS: frozenset[str] = frozenset(
    {
        Puzzle.DifficultyTier.EASY,
        Puzzle.DifficultyTier.MEDIUM,
        Puzzle.DifficultyTier.HARD,
        Puzzle.DifficultyTier.EXPERT,
    }
)


def _build_workspace_context(
    *,
    initial_mode: str = "solver",
    initial_puzzle: dict[str, object] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble shared template context for ``puzzles/workspace.html``.

    Args:
        initial_mode: Initial workspace mode (``"solver"`` or ``"play"``).
        initial_puzzle: Optional puzzle payload serialized via ``json_script``.
        extra: Optional additional template context keys (e.g. OpenGraph tags).

    Returns:
        Complete context dictionary for ``puzzles/workspace.html``.
    """
    presets = get_sample_presets()
    combo_context = _evaluate_killer_combinations(
        raw_size="2",
        raw_sum="3",
        raw_include="",
        raw_exclude="",
    )
    context: dict[str, Any] = {
        "presets": presets,
        "presets_json": json.dumps(presets),
        "variants": _VARIANT_METADATA,
        "board_rows": _BOARD_ROWS,
        "has_solve_result": False,
        "hint_requested": False,
        "initial_mode": initial_mode,
        "initial_puzzle": initial_puzzle,
        **combo_context,
    }
    if extra:
        context.update(extra)
    return context


def _serialize_puzzle_for_workspace(
    puzzle: Puzzle,
    *,
    daily_challenge_id: int | None = None,
) -> dict[str, object]:
    """Serialize a persisted ``Puzzle`` into the ``#initial-puzzle-data`` payload.

    Args:
        puzzle: Persisted :class:`puzzles.models.Puzzle` instance.
        daily_challenge_id: Optional :class:`puzzles.models.DailyChallenge` primary key.

    Returns:
        JSON-serializable dictionary matching the workspace hydration contract.
    """
    payload: dict[str, object] = {
        "slug": puzzle.slug,
        "variant": str(puzzle.variant),
        "difficulty": puzzle.difficulty_tier or Puzzle.DifficultyTier.EASY,
        "grid": puzzle.givens,
        "cages": list(puzzle.cages_json or []),
        "modifiers": list(puzzle.modifiers_json or []),
        "solution": puzzle.solution,
        "share_url": reverse("puzzles:puzzle_detail", kwargs={"slug": puzzle.slug}),
        "print_url": reverse("puzzles:puzzle_print", kwargs={"slug": puzzle.slug}),
    }
    if daily_challenge_id is not None:
        payload["daily_challenge_id"] = daily_challenge_id
    return payload


def _parse_json_object(request: HttpRequest) -> tuple[dict[str, Any] | None, HttpResponse | None]:
    """Decode a JSON object request body with a uniform HTTP 400 fallback.

    Args:
        request: Incoming HTTP request with a JSON body.

    Returns:
        Pair ``(data, error_response)`` where ``error_response`` is ``None`` on success.
    """
    try:
        raw_text = request.body.decode("utf-8")
        decoded = json.loads(raw_text) if raw_text.strip() else {}
    except ValueError:
        return None, _build_bad_request_response(
            request,
            error_code="invalid_json",
            detail="Request body must be valid UTF-8 JSON.",
        )
    if not isinstance(decoded, dict):
        return None, _build_bad_request_response(
            request,
            error_code="invalid_json",
            detail="JSON payload must be an object.",
        )
    return decoded, None


def _build_print_grid_rows(puzzle: Puzzle, *, solution: str | None) -> list[list[dict[str, Any]]]:
    """Build 9x9 printable cell metadata including 3x3 box and Killer cage border classes.

    Args:
        puzzle: Persisted :class:`puzzles.models.Puzzle` instance.
        solution: Optional 81-character solved digit string.

    Returns:
        Nine-element list of nine-element cell metadata lists for ``puzzles/print.html``.
    """
    cell_to_cage: dict[tuple[int, int], int] = {}
    cage_top_left_sum: dict[tuple[int, int], int] = {}
    for cage_idx, cage_dict in enumerate(puzzle.cages_json or []):
        if not isinstance(cage_dict, dict):
            continue
        raw_cells = cage_dict.get("cells")
        raw_sum = cage_dict.get("target_sum")
        if not isinstance(raw_cells, list) or not isinstance(raw_sum, int):
            continue
        coords: list[tuple[int, int]] = []
        for entry in raw_cells:
            if (
                isinstance(entry, list)
                and len(entry) == 2
                and isinstance(entry[0], int)
                and isinstance(entry[1], int)
            ):
                coord = (entry[0], entry[1])
                cell_to_cage[coord] = cage_idx
                coords.append(coord)
        if coords:
            top_left = min(coords)
            cage_top_left_sum[top_left] = raw_sum

    rows: list[list[dict[str, Any]]] = []
    for row in range(9):
        row_cells: list[dict[str, Any]] = []
        for col in range(9):
            idx = row * 9 + col
            given_ch = puzzle.givens[idx] if idx < len(puzzle.givens) else "0"
            sol_ch = solution[idx] if solution and idx < len(solution) else ""

            box_classes: list[str] = []
            if row in (3, 6):
                box_classes.append("border-t-2 border-t-slate-900 dark:border-t-slate-200")
            if col in (3, 6):
                box_classes.append("border-l-2 border-l-slate-900 dark:border-l-slate-200")

            cage_classes: list[str] = []
            cage_id = cell_to_cage.get((row, col))
            if cage_id is not None:
                if row > 0 and cell_to_cage.get((row - 1, col)) != cage_id:
                    cage_classes.append("border-t-dashed")
                if row < 8 and cell_to_cage.get((row + 1, col)) != cage_id:
                    cage_classes.append("border-b-dashed")
                if col > 0 and cell_to_cage.get((row, col - 1)) != cage_id:
                    cage_classes.append("border-l-dashed")
                if col < 8 and cell_to_cage.get((row, col + 1)) != cage_id:
                    cage_classes.append("border-r-dashed")

            row_cells.append(
                {
                    "index": idx,
                    "row": row,
                    "col": col,
                    "given": "" if given_ch == "0" else given_ch,
                    "solution_digit": sol_ch,
                    "cage_sum": cage_top_left_sum.get((row, col)),
                    "box_classes": " ".join(box_classes),
                    "cage_classes": " ".join(cage_classes),
                }
            )
        rows.append(row_cells)
    return rows


def _get_daily_attempts_queryset(request: HttpRequest) -> Any:
    """Return ``SolveAttempt`` queryset scoped to the current user or anonymous session.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        QuerySet of :class:`puzzles.models.SolveAttempt` rows linked to a daily
        challenge for this user or anonymous session.
    """
    if request.user.is_authenticated:
        return SolveAttempt.objects.filter(user=request.user, daily_challenge__isnull=False)
    session_token = request.session.get("sudoku_session_token", "")
    if isinstance(session_token, str) and session_token:
        return SolveAttempt.objects.filter(
            session_token=session_token,
            daily_challenge__isnull=False,
        )
    return SolveAttempt.objects.none()


@require_GET
def play_workspace(request: HttpRequest) -> HttpResponse:
    """Render the interactive Sudoku workspace initialized in Play Mode.

    Loads a ready pool puzzle when available, or falls back to the first
    curated Classic sample preset so the board is immediately playable.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        Full HTML document response for ``puzzles/workspace.html`` in Play Mode.
    """
    pool_puzzle = (
        Puzzle.objects.filter(
            is_pool_puzzle=True,
            solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        )
        .order_by("-created_at")
        .first()
    )
    if pool_puzzle is not None:
        initial_puzzle = _serialize_puzzle_for_workspace(pool_puzzle)
    else:
        default_preset = get_sample_presets()[0]
        raw_cages = default_preset.get("cages")
        initial_puzzle = {
            "variant": default_preset["variant"],
            "difficulty": default_preset["difficulty"],
            "grid": default_preset["grid"],
            "cages": list(raw_cages) if isinstance(raw_cages, list) else [],
        }

    context = _build_workspace_context(
        initial_mode="play",
        initial_puzzle=initial_puzzle,
    )
    return render(request, "puzzles/workspace.html", context)


@require_POST
def new_play_puzzle_view(request: HttpRequest) -> HttpResponse:
    """Serve a playable puzzle from the pre-warmed pool or generate one on demand.

    Triggers ``replenish_puzzle_pool_task`` via ``enqueue_on_commit`` whenever
    the matching pool bucket is running low.

    Args:
        request: Incoming HTTP POST request carrying ``{variant, difficulty}``.

    Returns:
        JSON payload with ``slug``, ``variant``, ``difficulty``, ``grid``,
        ``cages``, ``solution``, ``share_url``, and ``print_url``.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    data, error_response = _parse_json_object(request)
    if error_response is not None or data is None:
        return error_response or _build_bad_request_response(
            request,
            error_code="invalid_json",
            detail="Invalid JSON payload.",
        )

    variant = str(data.get("variant", Puzzle.Variant.CLASSIC)).strip().lower()
    difficulty = str(data.get("difficulty", Puzzle.DifficultyTier.EASY)).strip().lower()

    if variant not in {Puzzle.Variant.CLASSIC, Puzzle.Variant.KILLER}:
        return _build_bad_request_response(
            request,
            error_code="invalid_variant",
            detail=f"Unsupported variant {variant!r}; expected 'classic' or 'killer'.",
        )
    if difficulty not in _PLAY_DIFFICULTY_TIERS:
        return _build_bad_request_response(
            request,
            error_code="invalid_difficulty",
            detail=f"Unsupported difficulty {difficulty!r}.",
        )

    pool_qs = Puzzle.objects.filter(
        variant=variant,
        difficulty_tier=difficulty,
        is_pool_puzzle=True,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
    )
    pool_count = pool_qs.count()
    chosen_puzzle: Puzzle | None = None

    if pool_count > 0:
        selected_idx = secrets.randbelow(pool_count)
        chosen_puzzle = pool_qs.order_by("pk")[selected_idx]

    if pool_count <= 2:
        enqueue_on_commit(
            replenish_puzzle_pool_task,
            variant=variant,
            difficulty=difficulty,
            target_count=5,
        )

    if chosen_puzzle is None:
        difficulty_enum = DifficultyTier(difficulty)
        try:
            if variant == Puzzle.Variant.CLASSIC:
                generated = generate_classic_puzzle(difficulty_enum, timeout_seconds=1.5)
            else:
                generated = generate_killer_puzzle(difficulty_enum, timeout_seconds=1.5)
            chosen_puzzle, _created = get_or_create_puzzle(generated.puzzle)
            if not chosen_puzzle.solution:
                chosen_puzzle.solution = grid_to_string(generated.solution)
                chosen_puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
                chosen_puzzle.difficulty_tier = generated.report.tier.value
                chosen_puzzle.difficulty_score = generated.report.score
                chosen_puzzle.save(
                    update_fields=[
                        "solution",
                        "solution_status",
                        "difficulty_tier",
                        "difficulty_score",
                        "updated_at",
                    ]
                )
        except SolverTimeoutError:
            presets = get_sample_presets()
            fallback_preset = next(
                (preset for preset in presets if preset["variant"] == variant),
                presets[0],
            )
            domain_puzzle = SudokuPuzzle.from_dict(
                {
                    "variant": fallback_preset["variant"],
                    "grid": fallback_preset["grid"],
                    "cages": fallback_preset["cages"],
                }
            )
            chosen_puzzle, _created = get_or_create_puzzle(domain_puzzle)
            if not chosen_puzzle.solution:
                solve_res = solve_puzzle(domain_puzzle, max_solutions=1, timeout_seconds=2.0)
                if solve_res.solutions:
                    chosen_puzzle.solution = grid_to_string(solve_res.solutions[0])
                    chosen_puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
                    chosen_puzzle.save(update_fields=["solution", "solution_status", "updated_at"])

    return JsonResponse(
        {
            "slug": chosen_puzzle.slug,
            "variant": str(chosen_puzzle.variant),
            "difficulty": chosen_puzzle.difficulty_tier or difficulty,
            "grid": chosen_puzzle.givens,
            "cages": list(chosen_puzzle.cages_json or []),
            "solution": chosen_puzzle.solution,
            "share_url": reverse("puzzles:puzzle_detail", kwargs={"slug": chosen_puzzle.slug}),
            "print_url": reverse("puzzles:puzzle_print", kwargs={"slug": chosen_puzzle.slug}),
        }
    )


@require_POST
def import_puzzle_view(request: HttpRequest) -> HttpResponse:
    """Parse and validate a Classic text or Killer JSON puzzle import payload.

    Enforces sliding-window rate limits and the 64 KiB ``MAX_IMPORT_TEXT_BYTES``
    size limit (HTTP 413). Returns normalized ``variant``, ``grid``, ``cages``,
    and ``canonical_hash`` on success.

    Args:
        request: Incoming HTTP POST request carrying ``{"raw": "..."}`` or raw text.

    Returns:
        JSON puzzle payload (HTTP 200), HTTP 413 if oversized, or HTTP 400 with
        structured diagnostics (or CSP-safe HTML banner for partial requests).
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    if len(request.body) > MAX_IMPORT_TEXT_BYTES:
        detail = f"Import payload exceeds maximum allowed size of {MAX_IMPORT_TEXT_BYTES} bytes."
        if _is_partial_request(request):
            html = (
                '<div role="alert" data-puzzle-error-banner data-error-code="payload_too_large" '
                'class="rounded-xl border border-rose-200 bg-rose-50 p-4 text-rose-900 '
                'dark:border-rose-800/80 dark:bg-rose-950/60 dark:text-rose-100">'
                f'<p class="text-sm font-semibold">{escape(detail)}</p></div>'
            )
            return HttpResponse(html, status=413, content_type="text/html; charset=utf-8")
        return JsonResponse({"error": "payload_too_large", "details": [detail]}, status=413)

    try:
        body_text = request.body.decode("utf-8")
    except UnicodeDecodeError:
        return _build_bad_request_response(
            request,
            error_code="invalid_encoding",
            detail="Import payload must be valid UTF-8 text.",
        )

    raw_text = body_text
    content_type = request.content_type or ""
    if "application/json" in content_type.lower():
        try:
            decoded = json.loads(body_text)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, dict) and "raw" in decoded:
            raw_val = decoded["raw"]
            if not isinstance(raw_val, str):
                return JsonResponse(
                    {"error": "invalid_import", "details": ["'raw' field must be a string."]},
                    status=400,
                )
            raw_text = raw_val

    if len(raw_text.encode("utf-8")) > MAX_IMPORT_TEXT_BYTES:
        detail = f"Import text exceeds maximum allowed size of {MAX_IMPORT_TEXT_BYTES} bytes."
        return JsonResponse({"error": "payload_too_large", "details": [detail]}, status=413)

    try:
        puzzle = parse_puzzle_text(raw_text)
    except PuzzleValidationError as exc:
        details = list(exc.errors)
        if _is_partial_request(request):
            items_html = "".join(f"<li>{escape(err)}</li>" for err in details)
            html = (
                '<div role="alert" data-puzzle-error-banner data-error-code="invalid_import" '
                'class="rounded-xl border border-rose-200 bg-rose-50 p-4 text-rose-900 '
                'dark:border-rose-800/80 dark:bg-rose-950/60 dark:text-rose-100">'
                f'<ul class="list-disc pl-5 text-sm">{items_html}</ul></div>'
            )
            return HttpResponse(html, status=400, content_type="text/html; charset=utf-8")
        return JsonResponse({"error": "invalid_import", "details": details}, status=400)

    return JsonResponse(
        {
            "variant": puzzle.variant.value,
            "grid": puzzle.to_string(),
            "cages": [cage.to_dict() for cage in puzzle.cages],
            "canonical_hash": puzzle.canonical_hash(),
        }
    )


@require_POST
def export_puzzle_view(request: HttpRequest) -> HttpResponse:
    """Export a validated Classic or Killer Sudoku puzzle as a string or canonical JSON.

    Args:
        request: Incoming HTTP POST request carrying a puzzle payload and ``format``.

    Returns:
        JSON response ``{"format": ..., "content": ...}`` or HTTP 400 on error.
    """
    parsed, error_response = parse_and_validate_puzzle_request(request)
    if error_response is not None:
        return error_response
    if parsed is None:
        return _build_bad_request_response(
            request,
            error_code="invalid_payload",
            detail="Puzzle payload failed validation.",
        )

    fmt = str(parsed.raw_data.get("format", "string")).strip().lower()
    if fmt == "string":
        if parsed.puzzle.variant is not PuzzleVariant.CLASSIC:
            return _build_bad_request_response(
                request,
                error_code="invalid_export_format",
                detail="Classic string export is only supported for Classic Sudoku puzzles.",
            )
        content = export_classic_string(parsed.puzzle)
    elif fmt == "json":
        if parsed.puzzle.variant is PuzzleVariant.KILLER:
            content = export_killer_json(parsed.puzzle)
        else:
            content = json.dumps(
                {
                    "variant": PuzzleVariant.CLASSIC.value,
                    "grid": parsed.puzzle.to_string(),
                    "cages": [],
                },
                indent=2,
            )
    else:
        return _build_bad_request_response(
            request,
            error_code="invalid_export_format",
            detail=f"Unsupported export format {fmt!r}; expected 'string' or 'json'.",
        )

    return JsonResponse({"format": fmt, "content": content})


@require_POST
def share_puzzle_view(request: HttpRequest) -> HttpResponse:
    """Persist or deduplicate a puzzle and return its canonical share and print URLs.

    Args:
        request: Incoming HTTP POST request carrying a Classic or Killer puzzle payload.

    Returns:
        JSON response containing ``slug``, ``share_url``, and ``print_url``.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    parsed, error_response = parse_and_validate_puzzle_request(request)
    if error_response is not None:
        return error_response
    if parsed is None:
        return _build_bad_request_response(
            request,
            error_code="invalid_payload",
            detail="Puzzle payload failed validation.",
        )

    created_by = request.user if request.user.is_authenticated else None
    puzzle, _created = get_or_create_puzzle(parsed.puzzle, created_by=created_by)
    return JsonResponse(
        {
            "slug": puzzle.slug,
            "share_url": reverse("puzzles:puzzle_detail", kwargs={"slug": puzzle.slug}),
            "print_url": reverse("puzzles:puzzle_print", kwargs={"slug": puzzle.slug}),
        }
    )


@require_GET
def puzzle_detail_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a shareable puzzle permalink in Play or Solver mode with OpenGraph metadata.

    Args:
        request: Incoming HTTP GET request.
        slug: Unique URL slug identifying the :class:`puzzles.models.Puzzle`.

    Returns:
        Rendered ``puzzles/workspace.html`` response or HTTP 404 for unknown slugs.
    """
    puzzle = get_object_or_404(Puzzle, slug=slug)
    mode_param = request.GET.get("mode", "").strip().lower()
    initial_mode = "solver" if mode_param == "solver" else "play"

    is_saved = bool(
        request.user.is_authenticated
        and SavedPuzzle.objects.filter(user=request.user, puzzle=puzzle).exists()
    )

    variant_label = puzzle.get_variant_display()
    difficulty_label = puzzle.get_difficulty_tier_display() if puzzle.difficulty_tier else "Custom"
    clue_count = sum(1 for ch in puzzle.givens if ch != "0")
    cage_count = len(puzzle.cages_json or [])
    cage_suffix = f", {cage_count} cages" if puzzle.variant == Puzzle.Variant.KILLER else ""

    og_title = f"{difficulty_label} {variant_label} Sudoku · {puzzle.slug}"
    og_description = (
        f"Play or solve this {difficulty_label.lower()} {variant_label} Sudoku "
        f"({clue_count} clues{cage_suffix})."
    )

    context = _build_workspace_context(
        initial_mode=initial_mode,
        initial_puzzle=_serialize_puzzle_for_workspace(puzzle),
        extra={
            "puzzle_obj": puzzle,
            "is_saved": is_saved,
            "og_title": og_title,
            "og_description": og_description,
        },
    )
    return render(request, "puzzles/workspace.html", context)


@require_GET
def puzzle_print_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a print-optimized single-page sheet for a Classic or Killer puzzle.

    Supports ``?solution=1`` to append a second solution page separated by a
    CSS print page break.

    Args:
        request: Incoming HTTP GET request.
        slug: Unique URL slug identifying the :class:`puzzles.models.Puzzle`.

    Returns:
        Rendered ``puzzles/print.html`` response or HTTP 404 for unknown slugs.
    """
    puzzle = get_object_or_404(Puzzle, slug=slug)
    include_solution = request.GET.get("solution", "").strip().lower() in {"1", "true", "yes"}

    solution_str = puzzle.solution
    if include_solution and not solution_str:
        solve_res = solve_puzzle(puzzle.to_domain_puzzle(), max_solutions=1, timeout_seconds=2.0)
        if solve_res.status in (SolveStatus.SOLVED_UNIQUE, SolveStatus.SOLVED_MULTIPLE):
            solution_str = grid_to_string(solve_res.solutions[0])

    print_rows = _build_print_grid_rows(puzzle, solution=solution_str)
    clue_count = sum(1 for ch in puzzle.givens if ch != "0")
    cage_count = len(puzzle.cages_json or [])

    context: dict[str, Any] = {
        "puzzle": puzzle,
        "variant_label": puzzle.get_variant_display(),
        "difficulty_label": (
            puzzle.get_difficulty_tier_display() if puzzle.difficulty_tier else "Custom"
        ),
        "clue_count": clue_count,
        "cage_count": cage_count,
        "include_solution": include_solution,
        "has_solution": bool(solution_str),
        "print_rows": print_rows,
    }
    return render(request, "puzzles/print.html", context)


@require_GET
def daily_hub_view(request: HttpRequest) -> HttpResponse:
    """Render the Daily Challenge Hub and browsable archive of UTC challenges.

    Strictly filters out future-dated challenges (``challenge_date <= today``)
    so pre-generated challenges are never leaked early.

    Args:
        request: Incoming HTTP GET request.

    Returns:
        Rendered ``puzzles/daily.html`` document or ``#daily_archive`` partial.
    """
    today = timezone.now().date()
    published_qs = (
        DailyChallenge.objects.filter(challenge_date__lte=today)
        .select_related("puzzle")
        .order_by("-challenge_date", "variant")
    )
    today_challenges = list(published_qs.filter(challenge_date=today))
    archive_challenges = list(published_qs[:60])

    attempts_qs = _get_daily_attempts_queryset(request)
    completed_pairs = list(
        attempts_qs.values_list("daily_challenge_id", "daily_challenge__challenge_date")
    )
    completed_challenge_ids = {pair[0] for pair in completed_pairs if pair[0] is not None}
    completed_dates = [pair[1] for pair in completed_pairs if pair[1] is not None]
    current_streak, longest_streak = compute_daily_streaks(completed_dates, today=today)

    context: dict[str, Any] = {
        "today_iso": today.isoformat(),
        "today_challenges": today_challenges,
        "archive_challenges": archive_challenges,
        "completed_challenge_ids": completed_challenge_ids,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
    }
    if _is_partial_request(request):
        return render(request, "puzzles/daily.html#daily_archive", context)
    return render(request, "puzzles/daily.html", context)


@require_GET
def daily_play_view(request: HttpRequest, challenge_date: str, variant: str) -> HttpResponse:
    """Render a published Daily Challenge in Play Mode with strict future-date gating.

    Args:
        request: Incoming HTTP GET request.
        challenge_date: ISO-8601 date string (``YYYY-MM-DD``).
        variant: Rule variant string (``"classic"`` or ``"killer"``).

    Returns:
        Rendered ``puzzles/workspace.html`` in Play Mode, or HTTP 404 if the
        date is invalid, in the future, or no challenge exists.
    """
    try:
        parsed_date = date.fromisoformat(challenge_date)
    except ValueError as exc:
        raise Http404("Invalid daily challenge date.") from exc

    today = timezone.now().date()
    if parsed_date > today:
        raise Http404("Daily challenge is not yet published.")

    normalized_variant = variant.strip().lower()
    if normalized_variant not in {Puzzle.Variant.CLASSIC, Puzzle.Variant.KILLER}:
        raise Http404("Unknown puzzle variant.")

    challenge = get_object_or_404(
        DailyChallenge.objects.select_related("puzzle"),
        challenge_date=parsed_date,
        variant=normalized_variant,
    )
    context = _build_workspace_context(
        initial_mode="play",
        initial_puzzle=_serialize_puzzle_for_workspace(
            challenge.puzzle,
            daily_challenge_id=challenge.pk,
        ),
        extra={"daily_challenge": challenge},
    )
    return render(request, "puzzles/workspace.html", context)


@require_POST
def daily_submit_view(request: HttpRequest) -> HttpResponse:
    """Verify a submitted Daily Challenge solution server-side and record a ``SolveAttempt``.

    Enforces strict future-date gating, validates all 81 digits against the
    authoritative domain puzzle via :func:`is_valid_solution`, persists a
    :class:`SolveAttempt` for the authenticated user or anonymous session token,
    and returns updated UTC streaks.

    Args:
        request: Incoming HTTP POST request with JSON completion payload.

    Returns:
        JSON payload ``{verified, attempt_id, current_streak, longest_streak}``
        on HTTP 200, HTTP 404 if the challenge is missing/future, or HTTP 400
        if the solution is invalid.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("solve", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    data, error_response = _parse_json_object(request)
    if error_response is not None or data is None:
        return error_response or _build_bad_request_response(
            request,
            error_code="invalid_json",
            detail="Invalid JSON payload.",
        )

    raw_challenge_id = data.get("daily_challenge_id")
    if isinstance(raw_challenge_id, bool) or not isinstance(raw_challenge_id, int):
        return _build_bad_request_response(
            request,
            error_code="invalid_daily_challenge",
            detail="daily_challenge_id must be an integer.",
        )

    today = timezone.now().date()
    challenge = (
        DailyChallenge.objects.select_related("puzzle")
        .filter(pk=raw_challenge_id, challenge_date__lte=today)
        .first()
    )
    if challenge is None:
        raise Http404("Daily challenge not found.")

    raw_grid = data.get("grid")
    digits: list[int] | None = None
    if isinstance(raw_grid, str) and len(raw_grid) == CELL_COUNT and raw_grid.isdigit():
        digits = [int(ch) for ch in raw_grid]
    elif (
        isinstance(raw_grid, list)
        and len(raw_grid) == CELL_COUNT
        and all(isinstance(v, int) and not isinstance(v, bool) for v in raw_grid)
    ):
        digits = list(raw_grid)

    if digits is None or not is_valid_solution(challenge.puzzle.to_domain_puzzle(), digits):
        return _build_bad_request_response(
            request,
            error_code="invalid_solution",
            detail="Submitted grid is not a valid solution for this daily challenge.",
        )

    raw_elapsed = data.get("elapsed_seconds", 0)
    raw_hints = data.get("hints_used", 0)
    raw_mistakes = data.get("mistakes_count", 0)

    elapsed_seconds = (
        max(0, raw_elapsed)
        if isinstance(raw_elapsed, int) and not isinstance(raw_elapsed, bool)
        else 0
    )
    hints_used = (
        max(0, min(32767, raw_hints))
        if isinstance(raw_hints, int) and not isinstance(raw_hints, bool)
        else 0
    )
    mistakes_count = (
        max(0, min(32767, raw_mistakes))
        if isinstance(raw_mistakes, int) and not isinstance(raw_mistakes, bool)
        else 0
    )

    user: Any = request.user if request.user.is_authenticated else None
    session_token = ""
    if user is None:
        existing_token = request.session.get("sudoku_session_token")
        if isinstance(existing_token, str) and existing_token:
            session_token = existing_token
        else:
            session_token = secrets.token_urlsafe(16)
            request.session["sudoku_session_token"] = session_token

    attempt = SolveAttempt.objects.create(
        puzzle=challenge.puzzle,
        user=user,
        daily_challenge=challenge,
        session_token=session_token,
        elapsed_seconds=elapsed_seconds,
        hints_used=hints_used,
        mistakes_count=mistakes_count,
    )

    completed_dates = list(
        _get_daily_attempts_queryset(request).values_list(
            "daily_challenge__challenge_date",
            flat=True,
        )
    )
    current_streak, longest_streak = compute_daily_streaks(completed_dates, today=today)

    return JsonResponse(
        {
            "verified": True,
            "attempt_id": attempt.pk,
            "current_streak": current_streak,
            "longest_streak": longest_streak,
        }
    )


# Fixed, user-facing messages for each OCR validation error code. Responses are
# built from this table instead of the exception text so that internal details
# never leak to clients (CodeQL py/stack-trace-exposure).
_OCR_ERROR_DETAILS: dict[str, str] = {
    "empty_image": "Uploaded image file is empty.",
    "invalid_image_format": (
        "Unsupported or invalid image format. Upload a valid PNG, JPEG, or WebP image."
    ),
}
_OCR_GENERIC_ERROR_DETAIL = "The uploaded image could not be processed."


def _public_ocr_error_detail(error_code: str, *, max_bytes: int) -> str:
    """Return a safe, user-facing message for an OCR validation error code.

    Args:
        error_code: Machine-readable error slug from :class:`OCRValidationError`.
        max_bytes: Configured maximum upload size, used for ``image_too_large``.

    Returns:
        A static message that never includes exception text.
    """
    if error_code == "image_too_large":
        return f"Uploaded image exceeds the maximum size of {max_bytes} bytes."
    return _OCR_ERROR_DETAILS.get(error_code, _OCR_GENERIC_ERROR_DETAIL)


def _build_ocr_error_response(
    request: HttpRequest,
    *,
    error_code: str,
    detail: str,
    status: int,
) -> HttpResponse:
    """Build a consistent HTML partial or JSON error response for OCR uploads.

    Args:
        request: Incoming Django HTTP request.
        error_code: Machine-readable error slug.
        detail: Human-readable explanation of the validation error.
        status: HTTP status code (``400`` or ``413``).

    Returns:
        HTML alert fragment for partial requests, or ``JsonResponse`` otherwise.
    """
    if _is_partial_request(request):
        html = (
            f'<div role="alert" data-ocr-error data-error-code="{escape(error_code)}" '
            'class="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900 '
            'dark:border-rose-800/80 dark:bg-rose-950/60 dark:text-rose-100">'
            f"{escape(detail)}</div>"
        )
        return HttpResponse(html, status=status, content_type="text/html; charset=utf-8")
    return JsonResponse({"error": error_code, "detail": detail}, status=status)


@require_POST
def ocr_import_view(request: HttpRequest) -> HttpResponse:
    """Validate an uploaded puzzle photo/screenshot and enqueue background OCR extraction.

    Enforces the ``async_job`` Redis sliding-window rate limit, validates file
    size (<= 5 MiB) and magic bytes (PNG/JPEG/WebP), strips EXIF metadata into
    a private temporary file, creates an :class:`OCRImportJob`, schedules
    :func:`process_ocr_import_task` via ``enqueue_on_commit``, and returns
    HTTP 202 rendering ``puzzles/workspace.html#ocr_pending``.

    Args:
        request: Incoming HTTP POST multipart request with ``image`` file.

    Returns:
        HTTP 202 rendered ``#ocr_pending`` partial, or HTTP 400/413/429 error.
    """
    client_id = get_client_identifier(request)
    decision = check_rate_limit("async_job", client_id)
    if not decision.allowed:
        return build_rate_limited_response(request, decision)

    uploaded = request.FILES.get("image")
    if uploaded is None:
        return _build_ocr_error_response(
            request,
            error_code="missing_image",
            detail="Please select a PNG, JPEG, or WebP image file to upload.",
            status=400,
        )

    max_bytes = get_max_ocr_image_bytes()
    uploaded_size = getattr(uploaded, "size", None)
    if isinstance(uploaded_size, int) and uploaded_size > max_bytes:
        return _build_ocr_error_response(
            request,
            error_code="image_too_large",
            detail=f"Uploaded image exceeds the maximum size of {max_bytes} bytes.",
            status=413,
        )

    raw_bytes = uploaded.read(max_bytes + 1)
    try:
        temp_path, _fmt = stage_validated_ocr_image(raw_bytes)
    except OCRValidationError as exc:
        # Log the full exception server-side; respond with a fixed message only.
        logger.info("OCR upload rejected: %s", exc.error_code, exc_info=exc)
        return _build_ocr_error_response(
            request,
            error_code=exc.error_code,
            detail=_public_ocr_error_detail(exc.error_code, max_bytes=max_bytes),
            status=exc.status_code,
        )

    from config.logging_utils import get_correlation_id

    try:
        job = OCRImportJob.objects.create()
        correlation_id = get_correlation_id()
        try:
            enqueue_on_commit(
                process_ocr_import_task,
                job.pk,
                str(temp_path),
                correlation_id=correlation_id,
            )
        except TypeError:
            enqueue_on_commit(process_ocr_import_task, job.pk, str(temp_path))
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    pending_context: dict[str, Any] = {
        "ocr_job": job,
        "ocr_job_token": job.job_token,
        "ocr_job_status": str(job.status),
        "ocr_poll_url": reverse("puzzles:ocr_status", kwargs={"job_token": job.job_token}),
    }
    return render(request, "puzzles/workspace.html#ocr_pending", pending_context, status=202)


@require_GET
def ocr_status_view(request: HttpRequest, job_token: str) -> HttpResponse:
    """Poll the status of a background ``OCRImportJob`` and return its partial.

    Returns ``#ocr_pending`` while the job is queued or running, and
    ``#ocr_result`` (with ``#ocr-payload-data`` embedded via ``json_script``)
    once the job has reached a terminal state.

    Args:
        request: Incoming HTTP GET polling request.
        job_token: Cryptographic token identifying the :class:`OCRImportJob`.

    Returns:
        Rendered HTML partial fragment (HTTP 200) or HTTP 404 if not found.
    """
    job = OCRImportJob.objects.filter(job_token=job_token).first()
    if job is None:
        return HttpResponse("OCR import job not found.", status=404, content_type="text/plain")

    if not job.is_terminal:
        pending_context: dict[str, Any] = {
            "ocr_job": job,
            "ocr_job_token": job.job_token,
            "ocr_job_status": str(job.status),
            "ocr_poll_url": reverse("puzzles:ocr_status", kwargs={"job_token": job.job_token}),
        }
        return render(request, "puzzles/workspace.html#ocr_pending", pending_context, status=200)

    raw_confidences = job.confidences_json if isinstance(job.confidences_json, list) else []
    confidences: list[float] = [
        float(val) for val in raw_confidences if isinstance(val, (int, float))
    ]
    low_confidence_cells = list(compute_low_confidence_cells(confidences))
    ocr_payload: dict[str, object] = {
        "grid": job.extracted_grid or ("0" * CELL_COUNT),
        "confidences": confidences,
        "low_confidence_cells": low_confidence_cells,
        "status": str(job.status),
        "error_message": job.error_message,
    }
    result_context: dict[str, Any] = {
        "ocr_job": job,
        "ocr_payload": ocr_payload,
        "ocr_status": str(job.status),
        "ocr_error_message": job.error_message,
        "ocr_low_confidence_count": len(low_confidence_cells),
    }
    return render(request, "puzzles/workspace.html#ocr_result", result_context, status=200)
