"""Views for the puzzles application using Django 6.0 Template Partials."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import escape
from django.views.decorators.http import require_GET, require_POST

from puzzles.models import Puzzle, SolveJob
from puzzles.presets import get_sample_presets
from puzzles.services.guards import parse_and_validate_puzzle_request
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
    serialize_solve_steps,
    solve_or_enqueue,
)
from puzzles.tasks import generate_token
from sudoku_engine.combinations import get_cage_combinations
from sudoku_engine.logical_solver import get_next_hint, solve_logically
from sudoku_engine.models import SolveStep

logger = logging.getLogger(__name__)

_PLATFORM_FEATURES: tuple[str, ...] = (
    "Python 3.14 & Django 6.0",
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
