"""Versioned public JSON REST API views (``/api/v1/``) with RFC 9457 errors."""

from __future__ import annotations

import json
import logging
from typing import Final

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from api.auth import (
    ANONYMOUS_API_RATE_LIMIT,
    attach_rate_limit_headers,
    authenticate_and_rate_limit,
)
from api.models import DEFAULT_API_KEY_RATE_LIMIT
from api.openapi import build_openapi_schema
from api.problem import method_not_allowed_problem, problem_response
from puzzles.models import SolveJob
from puzzles.services.guards import MAX_PUZZLE_PAYLOAD_BYTES
from puzzles.services.solver_service import (
    grid_to_string,
    serialize_solve_steps,
    solve_or_enqueue,
)
from sudoku_engine.combinations import get_cage_combinations
from sudoku_engine.exceptions import PuzzleValidationError, SolverTimeoutError
from sudoku_engine.generator import generate_classic_puzzle, generate_killer_puzzle
from sudoku_engine.logical_solver import get_next_hint
from sudoku_engine.models import DifficultyTier, PuzzleVariant, SudokuPuzzle
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "docs",
    "generate",
    "hints",
    "job_status",
    "killer_combinations",
    "openapi_schema",
    "solve",
    "validate",
]

logger = logging.getLogger(__name__)

_VALID_SOLVE_MODES: Final[frozenset[str]] = frozenset(
    {
        SolveJob.Mode.SOLVE,
        SolveJob.Mode.STEPS,
        SolveJob.Mode.UNIQUENESS,
    }
)

# Job error messages written by application code itself (never derived from
# exception text). Only these are echoed verbatim to API clients; anything
# else stored on ``SolveJob.error_message`` (for example ``str(exc)`` from a
# crashed worker) is replaced with a generic message to avoid leaking
# internal details such as file paths or stack fragments.
_PUBLIC_JOB_ERROR_MESSAGES: Final[tuple[str, ...]] = (
    "Solver exceeded time budget.",
    "Concurrent background job limit exceeded.",
)
_GENERIC_JOB_FAILURE_MESSAGE: Final[str] = "Solve job failed due to an internal error."
_GENERIC_JOB_TIMEOUT_MESSAGE: Final[str] = "Solver exceeded time budget."


def _public_job_error_message(job: SolveJob) -> str:
    """Return a client-safe error message for a solve job.

    Known application-authored messages are passed through as constants;
    any other stored error text is replaced with a generic message keyed on
    the job status, so raw exception text never reaches the response.

    Args:
        job: Solve job whose error state is being reported.

    Returns:
        Empty string when the job has no error, otherwise a safe message.
    """
    if not job.error_message:
        return ""
    for message in _PUBLIC_JOB_ERROR_MESSAGES:
        if job.error_message == message:
            # Return the constant (not the stored value) so no stored text flows out.
            return message
    if job.status == SolveJob.Status.TIMEOUT:
        return _GENERIC_JOB_TIMEOUT_MESSAGE
    return _GENERIC_JOB_FAILURE_MESSAGE


def _get_max_payload_bytes() -> int:
    """Return the maximum permitted API request body size in bytes.

    Returns:
        Configured ``MAX_PUZZLE_PAYLOAD_BYTES`` setting, defaulting to 64 KiB.
    """
    value = getattr(settings, "MAX_PUZZLE_PAYLOAD_BYTES", MAX_PUZZLE_PAYLOAD_BYTES)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return MAX_PUZZLE_PAYLOAD_BYTES


def _parse_json_object_body(
    request: HttpRequest,
) -> tuple[dict[str, object] | None, JsonResponse | None]:
    """Enforce the 64 KiB payload guard and decode a UTF-8 JSON object body.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        A ``(data, error_response)`` pair where ``error_response`` is an RFC 9457
        HTTP 400 or 413 :class:`JsonResponse` on failure.
    """
    max_bytes = _get_max_payload_bytes()

    content_length_header = request.META.get("CONTENT_LENGTH")
    if content_length_header not in (None, ""):
        try:
            declared_length = int(content_length_header)
        except ValueError, TypeError:
            return (
                None,
                problem_response(
                    status=400,
                    title="Bad Request",
                    detail="Invalid Content-Length header.",
                    problem_type="https://sudoku-solver.dev/problems/invalid-request",
                ),
            )
        if declared_length < 0:
            return (
                None,
                problem_response(
                    status=400,
                    title="Bad Request",
                    detail="Invalid negative Content-Length header.",
                    problem_type="https://sudoku-solver.dev/problems/invalid-request",
                ),
            )
        if declared_length > max_bytes:
            return (
                None,
                problem_response(
                    status=413,
                    title="Payload Too Large",
                    detail=f"Request payload exceeds the maximum size of {max_bytes} bytes.",
                    problem_type="https://sudoku-solver.dev/problems/payload-too-large",
                ),
            )

    body = request.body
    if len(body) > max_bytes:
        return (
            None,
            problem_response(
                status=413,
                title="Payload Too Large",
                detail=f"Request payload exceeds the maximum size of {max_bytes} bytes.",
                problem_type="https://sudoku-solver.dev/problems/payload-too-large",
            ),
        )

    if not body:
        return (
            None,
            problem_response(
                status=400,
                title="Bad Request",
                detail="Request body must contain a JSON object.",
                problem_type="https://sudoku-solver.dev/problems/empty-payload",
            ),
        )

    try:
        decoded = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return (
            None,
            problem_response(
                status=400,
                title="Bad Request",
                detail="Request body must be valid UTF-8 JSON.",
                problem_type="https://sudoku-solver.dev/problems/invalid-json",
            ),
        )

    if not isinstance(decoded, dict):
        return (
            None,
            problem_response(
                status=400,
                title="Bad Request",
                detail="Request body must be a JSON object.",
                problem_type="https://sudoku-solver.dev/problems/invalid-payload",
            ),
        )

    return {str(key): value for key, value in decoded.items()}, None


def _parse_puzzle_from_data(
    raw_data: dict[str, object],
) -> tuple[SudokuPuzzle | None, list[str]]:
    """Deserialize and structurally validate a ``SudokuPuzzle`` from JSON data.

    Args:
        raw_data: Decoded JSON object dictionary.

    Returns:
        ``(puzzle, [])`` when valid, or ``(None, errors)`` when validation fails.
    """
    try:
        puzzle = SudokuPuzzle.from_dict(raw_data)
        assert_valid_puzzle(puzzle)
    except PuzzleValidationError as exc:
        return None, list(exc.errors)
    return puzzle, []


def _parse_digit_csv(raw_value: str, *, field_name: str) -> tuple[tuple[int, ...], str | None]:
    """Parse a comma-separated string of Sudoku digits (1..9) into a sorted tuple.

    Validation failures are reported as a client-facing message built only from
    the request input, never from exception text, so that internal exception
    details cannot leak into API responses.

    Args:
        raw_value: Raw query string such as ``"1,3,5"`` or ``""``.
        field_name: Query parameter name for error messages.

    Returns:
        ``(digits, None)`` with a sorted tuple of distinct digits in ``1..9`` on
        success, or ``((), message)`` when any token is invalid.
    """
    tokens = [token.strip() for token in raw_value.split(",") if token.strip()]
    parsed: set[int] = set()
    for token in tokens:
        try:
            digit = int(token)
        except ValueError:
            return (), f"Invalid digit {token!r} in '{field_name}'; expected integers 1 through 9."
        if not (1 <= digit <= 9):
            return (), f"Digit {digit} in '{field_name}' must be between 1 and 9."
        parsed.add(digit)
    return tuple(sorted(parsed)), None


@csrf_exempt
def solve(request: HttpRequest) -> JsonResponse:
    """Solve a Classic or Killer Sudoku puzzle synchronously or asynchronously.

    Accepts ``POST /api/v1/solve/`` with a JSON puzzle payload plus optional
    ``mode`` (``"solve"``, ``"steps"``, ``"uniqueness"``) and ``force_async``
    boolean flag.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        HTTP 200 JSON solve payload on fast-path resolution, HTTP 202 JSON job
        descriptor on asynchronous handoff, or RFC 9457 error response.
    """
    if request.method != "POST":
        return method_not_allowed_problem(["POST"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    raw_data, body_error = _parse_json_object_body(request)
    if body_error is not None or raw_data is None:
        return body_error or problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid JSON payload.",
        )

    raw_mode = raw_data.get("mode", SolveJob.Mode.SOLVE)
    if not isinstance(raw_mode, str) or raw_mode not in _VALID_SOLVE_MODES:
        return problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid 'mode'. Expected one of: solve, steps, uniqueness.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
        )

    raw_force_async = raw_data.get("force_async", False)
    if not isinstance(raw_force_async, bool):
        return problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid 'force_async'. Expected a boolean.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
        )

    puzzle, errors = _parse_puzzle_from_data(raw_data)
    if puzzle is None:
        return problem_response(
            status=400,
            title="Invalid Puzzle",
            detail="Puzzle payload failed structural validation.",
            problem_type="https://sudoku-solver.dev/problems/invalid-puzzle",
            errors=errors,
        )

    created_by = auth_ctx.api_key.user if auth_ctx.api_key is not None else None
    dispatch = solve_or_enqueue(
        puzzle,
        mode=raw_mode,
        force_async=raw_force_async,
        created_by=created_by,
    )

    if dispatch.source == "async" and dispatch.solve_job is not None:
        response = JsonResponse(
            {
                "status": "pending",
                "job_token": dispatch.solve_job.job_token,
                "status_url": reverse("api:job_status", args=[dispatch.solve_job.job_token]),
            },
            status=202,
        )
        return attach_rate_limit_headers(response, auth_ctx)

    payload = dispatch.cached_payload
    response = JsonResponse(
        {
            "slug": dispatch.puzzle.slug,
            "canonical_hash": payload.canonical_hash if payload else dispatch.puzzle.canonical_hash,
            "source": dispatch.source,
            "solution_status": (
                payload.solution_status if payload else dispatch.puzzle.solution_status
            ),
            "solution": payload.solution if payload else dispatch.puzzle.solution,
            "second_solution": (
                payload.second_solution if payload else dispatch.puzzle.second_solution
            ),
            "difficulty_tier": (
                payload.difficulty_tier if payload else dispatch.puzzle.difficulty_tier
            ),
            "difficulty_score": (
                payload.difficulty_score if payload else dispatch.puzzle.difficulty_score
            ),
            "steps": list(payload.steps_json) if payload else [],
        },
        status=200,
    )
    return attach_rate_limit_headers(response, auth_ctx)


def job_status(request: HttpRequest, job_token: str) -> JsonResponse:
    """Return the lifecycle status and solved payload of a background solve job.

    Args:
        request: Incoming Django HTTP request.
        job_token: Unique opaque token identifying the :class:`SolveJob`.

    Returns:
        HTTP 200 JSON job status payload, HTTP 404 RFC 9457 problem if not
        found, or HTTP 401/405/429 RFC 9457 problem response.
    """
    if request.method != "GET":
        return method_not_allowed_problem(["GET"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    job = SolveJob.objects.select_related("puzzle").filter(job_token=job_token).first()
    if job is None:
        return problem_response(
            status=404,
            title="Not Found",
            detail="Solve job was not found.",
            problem_type="https://sudoku-solver.dev/problems/job-not-found",
        )

    body: dict[str, object] = {
        "job_token": job.job_token,
        "mode": job.mode,
        "status": job.status,
        "is_terminal": job.is_terminal,
        "duration_ms": job.duration_ms,
        "error_message": _public_job_error_message(job),
    }
    if job.status == SolveJob.Status.SUCCEEDED:
        puzzle = job.puzzle
        body["result"] = {
            "slug": puzzle.slug,
            "canonical_hash": puzzle.canonical_hash,
            "solution_status": puzzle.solution_status,
            "solution": puzzle.solution,
            "second_solution": puzzle.second_solution,
            "difficulty_tier": puzzle.difficulty_tier,
            "difficulty_score": puzzle.difficulty_score,
            "steps": list(puzzle.steps_json) if isinstance(puzzle.steps_json, list) else [],
        }

    return attach_rate_limit_headers(JsonResponse(body, status=200), auth_ctx)


@csrf_exempt
def validate(request: HttpRequest) -> JsonResponse:
    """Validate a Classic or Killer Sudoku JSON payload without solving it.

    Returns HTTP 200 ``{"valid": bool, "variant": ..., "canonical_hash": ..., "errors": [...]}``
    for well-formed JSON objects, and HTTP 400/413 RFC 9457 problem responses for
    malformed JSON or oversized bodies.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        HTTP 200 validation report or RFC 9457 error response.
    """
    if request.method != "POST":
        return method_not_allowed_problem(["POST"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    raw_data, body_error = _parse_json_object_body(request)
    if body_error is not None or raw_data is None:
        return body_error or problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid JSON payload.",
        )

    puzzle, errors = _parse_puzzle_from_data(raw_data)
    if puzzle is None:
        raw_variant = raw_data.get("variant")
        response = JsonResponse(
            {
                "valid": False,
                "variant": raw_variant if isinstance(raw_variant, str) else None,
                "canonical_hash": None,
                "errors": errors,
            },
            status=200,
        )
        return attach_rate_limit_headers(response, auth_ctx)

    response = JsonResponse(
        {
            "valid": True,
            "variant": puzzle.variant.value,
            "canonical_hash": puzzle.canonical_hash(),
            "errors": [],
        },
        status=200,
    )
    return attach_rate_limit_headers(response, auth_ctx)


@csrf_exempt
def hints(request: HttpRequest) -> JsonResponse:
    """Compute the next human-style logical deduction hint for a puzzle.

    Args:
        request: Incoming Django HTTP request carrying a JSON puzzle payload and
            optional ``allow_fallback`` boolean flag.

    Returns:
        HTTP 200 JSON containing the next logical hint step (or
        ``{"hint": None, "solved": True}`` when the board is already complete),
        or an RFC 9457 error response.
    """
    if request.method != "POST":
        return method_not_allowed_problem(["POST"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    raw_data, body_error = _parse_json_object_body(request)
    if body_error is not None or raw_data is None:
        return body_error or problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid JSON payload.",
        )

    allow_fallback = raw_data.get("allow_fallback", True)
    if not isinstance(allow_fallback, bool):
        return problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid 'allow_fallback'. Expected a boolean.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
        )

    puzzle, errors = _parse_puzzle_from_data(raw_data)
    if puzzle is None:
        return problem_response(
            status=400,
            title="Invalid Puzzle",
            detail="Puzzle payload failed structural validation.",
            problem_type="https://sudoku-solver.dev/problems/invalid-puzzle",
            errors=errors,
        )

    if all(val != 0 for val in puzzle.grid):
        return attach_rate_limit_headers(
            JsonResponse({"hint": None, "solved": True}, status=200),
            auth_ctx,
        )

    step = get_next_hint(puzzle, allow_fallback=allow_fallback)
    if step is None:
        return attach_rate_limit_headers(
            JsonResponse({"hint": None, "solved": False}, status=200),
            auth_ctx,
        )

    serialized = serialize_solve_steps([step])[0]
    response = JsonResponse(
        {
            "solved": False,
            "hint": serialized,
            **serialized,
        },
        status=200,
    )
    return attach_rate_limit_headers(response, auth_ctx)


def killer_combinations(request: HttpRequest) -> JsonResponse:
    """Return valid Killer Sudoku cage digit combinations for query constraints.

    Query parameters:
        - ``size`` (required): Cage size integer ``1..9``.
        - ``sum`` (required): Target cage sum integer ``1..45``.
        - ``include`` (optional): Comma-separated required digits ``1..9``.
        - ``exclude`` (optional): Comma-separated excluded digits ``1..9``.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        HTTP 200 JSON combination listing, or HTTP 400/401/405/429 RFC 9457
        problem response.
    """
    if request.method != "GET":
        return method_not_allowed_problem(["GET"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    raw_size = request.GET.get("size", "").strip()
    raw_sum = request.GET.get("sum", "").strip()
    raw_include = request.GET.get("include", "")
    raw_exclude = request.GET.get("exclude", "")

    errors: list[str] = []
    size: int | None = None
    target_sum: int | None = None
    include_digits: tuple[int, ...] = ()
    exclude_digits: tuple[int, ...] = ()

    if not raw_size:
        errors.append("Query parameter 'size' is required (integer 1..9).")
    else:
        try:
            size = int(raw_size)
        except ValueError:
            errors.append(f"Invalid 'size' value {raw_size!r}; expected an integer 1..9.")
        else:
            if not (1 <= size <= 9):
                errors.append(f"Invalid 'size' value {size}; expected an integer 1..9.")

    if not raw_sum:
        errors.append("Query parameter 'sum' is required (integer 1..45).")
    else:
        try:
            target_sum = int(raw_sum)
        except ValueError:
            errors.append(f"Invalid 'sum' value {raw_sum!r}; expected an integer 1..45.")
        else:
            if not (1 <= target_sum <= 45):
                errors.append(f"Invalid 'sum' value {target_sum}; expected an integer 1..45.")

    include_digits, include_error = _parse_digit_csv(raw_include, field_name="include")
    if include_error is not None:
        errors.append(include_error)

    exclude_digits, exclude_error = _parse_digit_csv(raw_exclude, field_name="exclude")
    if exclude_error is not None:
        errors.append(exclude_error)

    if errors or size is None or target_sum is None:
        return problem_response(
            status=400,
            title="Invalid Query Parameters",
            detail="One or more Killer combination query parameters are invalid.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
            errors=errors,
        )

    try:
        combinations = get_cage_combinations(
            size,
            target_sum,
            include=include_digits,
            exclude=exclude_digits,
        )
    except ValueError:
        # Inputs are pre-validated above, so this is unexpected. Log the details
        # server-side and return a generic message instead of the exception text.
        logger.warning(
            "API killer combinations rejected parameters",
            exc_info=True,
            extra={"event": "api_combinations_invalid"},
        )
        return problem_response(
            status=400,
            title="Invalid Query Parameters",
            detail="One or more Killer combination query parameters are invalid.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
        )

    response = JsonResponse(
        {
            "size": size,
            "sum": target_sum,
            "include": list(include_digits),
            "exclude": list(exclude_digits),
            "count": len(combinations),
            "combinations": [list(combo) for combo in combinations],
        },
        status=200,
    )
    return attach_rate_limit_headers(response, auth_ctx)


@csrf_exempt
def generate(request: HttpRequest) -> JsonResponse:
    """Generate a uniquely solvable Classic or Killer Sudoku puzzle on demand.

    Request JSON body:
        - ``variant``: ``"classic"`` (default) or ``"killer"``.
        - ``difficulty``: ``"easy"``, ``"medium"`` (default), ``"hard"``,
          ``"expert"``, or ``"diabolical"``.
        - ``symmetric``: Optional boolean for Classic 180-degree symmetry
          (default ``True``).
        - ``seed``: Optional integer seed for deterministic output.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        HTTP 200 JSON generated puzzle bundle, or RFC 9457 error response.
    """
    if request.method != "POST":
        return method_not_allowed_problem(["POST"])

    auth_ctx, auth_error = authenticate_and_rate_limit(request)
    if auth_error is not None or auth_ctx is None:
        return auth_error or problem_response(
            status=401,
            title="Unauthorized",
            detail="Authentication failed.",
        )

    raw_data, body_error = _parse_json_object_body(request)
    if body_error is not None or raw_data is None:
        return body_error or problem_response(
            status=400,
            title="Bad Request",
            detail="Invalid JSON payload.",
        )

    errors: list[str] = []
    raw_variant = raw_data.get("variant", PuzzleVariant.CLASSIC.value)
    variant: PuzzleVariant | None = None
    if isinstance(raw_variant, str):
        try:
            variant = PuzzleVariant(raw_variant.strip().lower())
        except ValueError:
            errors.append(f"Invalid 'variant' {raw_variant!r}; expected 'classic' or 'killer'.")
    else:
        errors.append("Invalid 'variant'; expected 'classic' or 'killer'.")

    raw_difficulty = raw_data.get("difficulty", DifficultyTier.MEDIUM.value)
    difficulty: DifficultyTier | None = None
    if isinstance(raw_difficulty, str):
        try:
            difficulty = DifficultyTier(raw_difficulty.strip().lower())
        except ValueError:
            errors.append(
                f"Invalid 'difficulty' {raw_difficulty!r}; expected one of: "
                "easy, medium, hard, expert, diabolical."
            )
    else:
        errors.append("Invalid 'difficulty'; expected a difficulty tier string.")

    raw_symmetric = raw_data.get("symmetric", True)
    symmetric = True
    if isinstance(raw_symmetric, bool):
        symmetric = raw_symmetric
    else:
        errors.append("Invalid 'symmetric'; expected a boolean.")

    raw_seed = raw_data.get("seed")
    seed: int | None = None
    if raw_seed is None:
        seed = None
    elif isinstance(raw_seed, int) and not isinstance(raw_seed, bool):
        seed = raw_seed
    else:
        errors.append("Invalid 'seed'; expected an integer or null.")

    if errors or variant is None or difficulty is None:
        return problem_response(
            status=400,
            title="Invalid Generation Parameters",
            detail="One or more puzzle generation parameters are invalid.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
            errors=errors,
        )

    try:
        if variant is PuzzleVariant.KILLER:
            generated = generate_killer_puzzle(difficulty=difficulty, seed=seed)
        else:
            generated = generate_classic_puzzle(
                difficulty=difficulty,
                symmetric=symmetric,
                seed=seed,
            )
    except SolverTimeoutError:
        logger.warning(
            "API puzzle generation timed out",
            exc_info=True,
            extra={
                "event": "api_generate_timeout",
                "variant": variant.value,
                "difficulty": difficulty.value,
            },
        )
        return problem_response(
            status=504,
            title="Gateway Timeout",
            detail="Puzzle generation timed out at the requested difficulty; please retry.",
            problem_type="https://sudoku-solver.dev/problems/generation-timeout",
        )
    except ValueError:
        # Parameters are pre-validated above; keep exception details in the logs only.
        logger.warning(
            "API puzzle generation rejected parameters",
            exc_info=True,
            extra={
                "event": "api_generate_invalid",
                "variant": variant.value,
                "difficulty": difficulty.value,
            },
        )
        return problem_response(
            status=400,
            title="Invalid Generation Parameters",
            detail="One or more puzzle generation parameters are invalid.",
            problem_type="https://sudoku-solver.dev/problems/invalid-parameter",
        )

    response = JsonResponse(
        {
            "variant": generated.puzzle.variant.value,
            "difficulty": generated.report.tier.value,
            "difficulty_score": generated.report.score,
            "grid": generated.puzzle.to_string(),
            "cages": [cage.to_dict() for cage in generated.puzzle.cages],
            "canonical_hash": generated.puzzle.canonical_hash(),
            "solution": grid_to_string(generated.solution),
        },
        status=200,
    )
    return attach_rate_limit_headers(response, auth_ctx)


def openapi_schema(request: HttpRequest) -> JsonResponse:
    """Serve the OpenAPI 3.1.0 JSON schema document for ``/api/v1/``.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        HTTP 200 JSON OpenAPI 3.1.0 specification, or HTTP 405 RFC 9457 problem.
    """
    if request.method != "GET":
        return method_not_allowed_problem(["GET"])
    return JsonResponse(build_openapi_schema(), status=200)


def docs(request: HttpRequest) -> HttpResponse:
    """Render the strict CSP-compliant HTML documentation page for ``/api/v1/``.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        Rendered ``api/docs.html`` page or HTTP 405 RFC 9457 problem response.
    """
    if request.method != "GET":
        return method_not_allowed_problem(["GET"])

    schema = build_openapi_schema()
    context = {
        "openapi_version": schema["openapi"],
        "openapi_url": reverse("api:openapi_schema"),
        "anonymous_rate_limit": ANONYMOUS_API_RATE_LIMIT,
        "authenticated_rate_limit": DEFAULT_API_KEY_RATE_LIMIT,
        "max_payload_kib": _get_max_payload_bytes() // 1024,
    }
    return render(request, "api/docs.html", context)
