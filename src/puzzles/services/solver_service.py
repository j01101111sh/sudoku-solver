"""Redis caching layer, canonical deduplication, and sync/async solve dispatch service."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.cache import cache

from puzzles.models import Puzzle, SolveJob
from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    PuzzleValidationError,
    SolverTimeoutError,
    UnsolvablePuzzleError,
)
from sudoku_engine.grading import grade_puzzle
from sudoku_engine.logical_solver import solve_logically
from sudoku_engine.models import SolveResult, SolveStatus, SolveStep, SudokuPuzzle
from sudoku_engine.solver import solve_puzzle
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "CACHE_KEY_VERSION",
    "DEFAULT_SOLVE_CACHE_TTL_SECONDS",
    "DEFAULT_SYNC_BUDGET_SECONDS",
    "CachedSolvePayload",
    "SolveDispatchResult",
    "apply_solve_outcome_to_puzzle",
    "build_solve_cache_key",
    "get_cached_solution",
    "get_or_create_puzzle",
    "grid_to_string",
    "serialize_solve_steps",
    "set_cached_solution",
    "solve_or_enqueue",
]

logger = logging.getLogger(__name__)

CACHE_KEY_VERSION: str = "v1"
DEFAULT_SOLVE_CACHE_TTL_SECONDS: int = 3600
DEFAULT_SYNC_BUDGET_SECONDS: float = 0.15

_SOLVE_STATUS_TO_MODEL_STATUS: dict[SolveStatus, str] = {
    SolveStatus.SOLVED_UNIQUE: Puzzle.SolutionStatus.SOLVED_UNIQUE,
    SolveStatus.SOLVED_MULTIPLE: Puzzle.SolutionStatus.SOLVED_MULTIPLE,
    SolveStatus.UNSOLVABLE: Puzzle.SolutionStatus.UNSOLVABLE,
    SolveStatus.TIMEOUT: Puzzle.SolutionStatus.TIMEOUT,
}

_UNRESOLVED_MODEL_STATUSES: frozenset[str] = frozenset(
    {
        Puzzle.SolutionStatus.PENDING,
        Puzzle.SolutionStatus.TIMEOUT,
    }
)


def _get_solve_cache_ttl_seconds() -> int:
    """Return the configured solve cache TTL in seconds with safe fallback.

    Returns:
        Positive integer TTL in seconds read from ``settings.SOLVE_CACHE_TTL_SECONDS``,
        defaulting to :data:`DEFAULT_SOLVE_CACHE_TTL_SECONDS`.
    """
    raw = getattr(settings, "SOLVE_CACHE_TTL_SECONDS", DEFAULT_SOLVE_CACHE_TTL_SECONDS)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return DEFAULT_SOLVE_CACHE_TTL_SECONDS


def _get_sync_budget_seconds() -> float:
    """Return the configured synchronous solve budget in seconds with safe fallback.

    Returns:
        Non-negative float timeout in seconds read from
        ``settings.SOLVER_SYNC_BUDGET_SECONDS``, defaulting to
        :data:`DEFAULT_SYNC_BUDGET_SECONDS`.
    """
    raw = getattr(settings, "SOLVER_SYNC_BUDGET_SECONDS", DEFAULT_SYNC_BUDGET_SECONDS)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw >= 0:
        return float(raw)
    return DEFAULT_SYNC_BUDGET_SECONDS


def build_solve_cache_key(canonical_hash: str, *, version: str = CACHE_KEY_VERSION) -> str:
    """Build a versioned Redis cache key for a canonical puzzle digest.

    Args:
        canonical_hash: 64-character lowercase SHA-256 canonical puzzle digest.
        version: Cache key namespace version prefix (default :data:`CACHE_KEY_VERSION`).

    Returns:
        Versioned cache key of the form ``puzzle:solve:{version}:{canonical_hash}``.
    """
    return f"puzzle:solve:{version}:{canonical_hash}"


def grid_to_string(grid: Sequence[int]) -> str:
    """Serialize a flat sequence of cell digits into a compact string.

    Args:
        grid: Sequence of 81 integers representing Sudoku cell values.

    Returns:
        Row-major string concatenating each integer cell value.
    """
    return "".join(str(digit) for digit in grid)


def serialize_solve_steps(steps: Sequence[SolveStep]) -> list[dict[str, object]]:
    """Convert immutable domain ``SolveStep`` objects into JSON-serializable dicts.

    Args:
        steps: Ordered sequence of logical deduction steps from ``solve_logically``.

    Returns:
        List of JSON-compatible dictionaries suitable for ``Puzzle.steps_json`` and
        Redis cache payloads.
    """
    serialized: list[dict[str, object]] = []
    for step in steps:
        serialized.append(
            {
                "technique": step.technique.value,
                "difficulty_weight": step.difficulty_weight,
                "placements": [
                    {
                        "row": placement.coord.row,
                        "col": placement.coord.col,
                        "label": placement.coord.label,
                        "digit": placement.digit,
                    }
                    for placement in step.placements
                ],
                "eliminations": [
                    {
                        "row": elimination.coord.row,
                        "col": elimination.coord.col,
                        "label": elimination.coord.label,
                        "digits": list(elimination.digits),
                    }
                    for elimination in step.eliminations
                ],
                "highlight_cells": [[coord.row, coord.col] for coord in step.highlight_cells],
                "highlight_cages": list(step.highlight_cages),
                "explanation": step.explanation,
            }
        )
    return serialized


def _is_optional_str(value: object) -> bool:
    """Return ``True`` when ``value`` is ``None`` or a ``str``."""
    return value is None or isinstance(value, str)


def _is_optional_int(value: object) -> bool:
    """Return ``True`` when ``value`` is ``None`` or a non-bool ``int``."""
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _coerce_steps_json(raw: object) -> list[dict[str, object]] | None:
    """Validate and copy a cached ``steps_json`` value.

    Args:
        raw: Candidate steps list deserialized from cache or database.

    Returns:
        A list of shallow-copied dictionaries when valid, or ``None`` if malformed.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    normalized: list[dict[str, object]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None
        normalized.append({str(key): value for key, value in item.items()})
    return normalized


@dataclass(frozen=True, slots=True)
class CachedSolvePayload:
    """Immutable cacheable snapshot of a puzzle's solve outcome and grading metadata.

    Attributes:
        canonical_hash: Canonical SHA-256 hex digest identifying the puzzle.
        solution: Primary 81-digit solution string, or ``None`` if unsolved.
        second_solution: Alternate 81-digit solution string when multiple solutions exist.
        solution_status: Persisted ``Puzzle.SolutionStatus`` value.
        difficulty_tier: Optional ``Puzzle.DifficultyTier`` value.
        difficulty_score: Optional numeric difficulty score.
        steps_json: Serialized logical deduction steps (empty when not computed).
    """

    canonical_hash: str
    solution: str | None
    second_solution: str | None
    solution_status: str
    difficulty_tier: str | None
    difficulty_score: int | None
    steps_json: list[dict[str, object]]

    def to_dict(self) -> dict[str, object]:
        """Serialize this payload to a JSON-compatible dictionary for Redis storage.

        Returns:
            Dictionary containing all solve result, grading, and step fields.
        """
        return {
            "canonical_hash": self.canonical_hash,
            "solution": self.solution,
            "second_solution": self.second_solution,
            "solution_status": self.solution_status,
            "difficulty_tier": self.difficulty_tier,
            "difficulty_score": self.difficulty_score,
            "steps_json": list(self.steps_json),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> CachedSolvePayload | None:
        """Deserialize and validate a ``CachedSolvePayload`` from a cached mapping.

        Args:
            data: Mapping loaded from Django's cache backend.

        Returns:
            A validated :class:`CachedSolvePayload`, or ``None`` if ``data`` is
            missing required keys or contains malformed field types.
        """
        if not isinstance(data, Mapping):
            return None

        canonical_hash = data.get("canonical_hash")
        solution_status = data.get("solution_status")
        solution = data.get("solution")
        second_solution = data.get("second_solution")
        difficulty_tier = data.get("difficulty_tier")
        difficulty_score = data.get("difficulty_score")
        steps_json = _coerce_steps_json(data.get("steps_json"))

        if (
            not isinstance(canonical_hash, str)
            or not canonical_hash
            or not isinstance(solution_status, str)
            or not solution_status
            or not _is_optional_str(solution)
            or not _is_optional_str(second_solution)
            or not _is_optional_str(difficulty_tier)
            or not _is_optional_int(difficulty_score)
            or steps_json is None
        ):
            return None

        return cls(
            canonical_hash=canonical_hash,
            solution=solution if isinstance(solution, str) else None,
            second_solution=second_solution if isinstance(second_solution, str) else None,
            solution_status=solution_status,
            difficulty_tier=difficulty_tier if isinstance(difficulty_tier, str) else None,
            difficulty_score=(
                difficulty_score
                if isinstance(difficulty_score, int) and not isinstance(difficulty_score, bool)
                else None
            ),
            steps_json=steps_json,
        )

    @classmethod
    def from_puzzle(cls, puzzle: Puzzle) -> CachedSolvePayload:
        """Build a ``CachedSolvePayload`` snapshot from a ``Puzzle`` model instance.

        Args:
            puzzle: Persisted or updated :class:`puzzles.models.Puzzle` instance.

        Returns:
            Immutable :class:`CachedSolvePayload` mirroring the model's solve fields.
        """
        steps = _coerce_steps_json(puzzle.steps_json)
        return cls(
            canonical_hash=puzzle.canonical_hash,
            solution=puzzle.solution,
            second_solution=puzzle.second_solution,
            solution_status=puzzle.solution_status,
            difficulty_tier=puzzle.difficulty_tier,
            difficulty_score=puzzle.difficulty_score,
            steps_json=steps if steps is not None else [],
        )


@dataclass(frozen=True, slots=True)
class SolveDispatchResult:
    """Outcome of dispatching a puzzle solve request across cache, DB, sync, or async.

    Attributes:
        puzzle: Canonical persisted :class:`puzzles.models.Puzzle` record.
        source: Resolution path taken (``"cache"``, ``"database"``, ``"sync"``,
            or ``"async"``).
        solve_job: Created :class:`puzzles.models.SolveJob` when dispatched
            asynchronously; ``None`` for cache, database, and sync resolutions.
        cached_payload: Resolved :class:`CachedSolvePayload` for immediate
            resolutions; ``None`` when handed off asynchronously.
    """

    puzzle: Puzzle
    source: str
    solve_job: SolveJob | None
    cached_payload: CachedSolvePayload | None


def get_cached_solution(
    canonical_hash: str,
    *,
    version: str = CACHE_KEY_VERSION,
) -> CachedSolvePayload | None:
    """Fetch a cached solve payload from Redis with graceful outage degradation.

    Args:
        canonical_hash: Canonical SHA-256 hex digest identifying the puzzle.
        version: Cache key namespace version prefix.

    Returns:
        Deserialized :class:`CachedSolvePayload` on a valid cache hit, or ``None``
        on a cache miss, malformed payload, or Redis error.
    """
    cache_key = build_solve_cache_key(canonical_hash, version=version)
    try:
        raw = cache.get(cache_key)
    except Exception as exc:
        logger.warning(
            "Redis solve cache read failed; degrading gracefully to database lookup",
            extra={
                "event": "solve_cache_read_error",
                "canonical_hash": canonical_hash,
                "cache_key": cache_key,
                "version": version,
                "error_type": type(exc).__name__,
            },
        )
        return None

    if raw is None or not isinstance(raw, Mapping):
        return None
    return CachedSolvePayload.from_dict(raw)


def set_cached_solution(
    payload: CachedSolvePayload,
    *,
    version: str = CACHE_KEY_VERSION,
    timeout: int | None = None,
) -> bool:
    """Write a solve payload to Redis with graceful outage degradation.

    Args:
        payload: Immutable :class:`CachedSolvePayload` to store.
        version: Cache key namespace version prefix.
        timeout: Optional cache TTL in seconds; defaults to
            ``settings.SOLVE_CACHE_TTL_SECONDS`` or
            :data:`DEFAULT_SOLVE_CACHE_TTL_SECONDS`.

    Returns:
        ``True`` if the cache write succeeded; ``False`` if Redis raised an error.
    """
    cache_key = build_solve_cache_key(payload.canonical_hash, version=version)
    effective_timeout = _get_solve_cache_ttl_seconds() if timeout is None else timeout
    try:
        cache.set(cache_key, payload.to_dict(), timeout=effective_timeout)
    except Exception as exc:
        logger.warning(
            "Redis solve cache write failed; continuing without cache population",
            extra={
                "event": "solve_cache_write_error",
                "canonical_hash": payload.canonical_hash,
                "cache_key": cache_key,
                "version": version,
                "error_type": type(exc).__name__,
            },
        )
        return False
    return True


def _payload_satisfies_mode(
    *,
    mode: str,
    solution_status: str,
    steps_json: Sequence[Mapping[str, object]],
) -> bool:
    """Return ``True`` when cached/persisted artifacts satisfy the requested mode.

    Args:
        mode: Requested :class:`puzzles.models.SolveJob.Mode` value.
        solution_status: Stored :class:`puzzles.models.Puzzle.SolutionStatus` value.
        steps_json: Stored serialized logical solve steps.

    Returns:
        ``True`` if the stored status is resolved and includes steps whenever
        ``mode == SolveJob.Mode.STEPS`` on a uniquely solvable puzzle.
    """
    if solution_status in _UNRESOLVED_MODEL_STATUSES:
        return False
    return (
        mode != SolveJob.Mode.STEPS
        or bool(steps_json)
        or solution_status != Puzzle.SolutionStatus.SOLVED_UNIQUE
    )


def apply_solve_outcome_to_puzzle(
    puzzle: Puzzle,
    *,
    solve_result: SolveResult,
    include_steps: bool = False,
    include_grading: bool = False,
    step_timeout_seconds: float = 2.0,
) -> CachedSolvePayload:
    """Persist a solver outcome onto ``puzzle`` and warm the Redis cache.

    Updates ``solution``, ``second_solution``, and ``solution_status`` from
    ``solve_result``. When the puzzle is uniquely solvable and ``include_steps``
    or ``include_grading`` is requested, runs :func:`solve_logically` and
    :func:`grade_puzzle` within ``step_timeout_seconds`` to populate
    ``steps_json``, ``difficulty_tier``, and ``difficulty_score``.

    Args:
        puzzle: Target :class:`puzzles.models.Puzzle` instance to update and save.
        solve_result: Exact :class:`sudoku_engine.models.SolveResult` to persist.
        include_steps: When ``True`` on a uniquely solved puzzle, compute and
            persist serialized logical walkthrough steps and difficulty grading.
        include_grading: When ``True`` on a uniquely solved puzzle, compute and
            persist difficulty tier and numeric score even if steps are omitted.
        step_timeout_seconds: Wall-clock budget in seconds for logical step
            generation and difficulty grading.

    Returns:
        Immutable :class:`CachedSolvePayload` reflecting the persisted fields.
    """
    mapped_status = _SOLVE_STATUS_TO_MODEL_STATUS[solve_result.status]
    puzzle.solution_status = mapped_status
    puzzle.solution = (
        grid_to_string(solve_result.solutions[0]) if len(solve_result.solutions) >= 1 else None
    )
    puzzle.second_solution = (
        grid_to_string(solve_result.solutions[1]) if len(solve_result.solutions) >= 2 else None
    )

    if solve_result.status is SolveStatus.SOLVED_UNIQUE and (include_steps or include_grading):
        domain_puzzle = puzzle.to_domain_puzzle()
        if include_steps:
            logical_result = solve_logically(
                domain_puzzle,
                allow_fallback=True,
                timeout_seconds=step_timeout_seconds,
            )
            if logical_result.solved:
                puzzle.steps_json = serialize_solve_steps(logical_result.steps)

        try:
            report = grade_puzzle(domain_puzzle, timeout_seconds=step_timeout_seconds)
        except (
            SolverTimeoutError,
            UnsolvablePuzzleError,
            NonUniquePuzzleError,
            PuzzleValidationError,
        ) as exc:
            logger.warning(
                "Skipped difficulty grading after solve due to engine exception",
                extra={
                    "event": "solve_grading_skipped",
                    "canonical_hash": puzzle.canonical_hash,
                    "error_type": type(exc).__name__,
                },
            )
        else:
            puzzle.difficulty_tier = report.tier.value
            puzzle.difficulty_score = report.score

    if puzzle.pk is not None:
        puzzle.save(
            update_fields=[
                "solution",
                "second_solution",
                "solution_status",
                "difficulty_tier",
                "difficulty_score",
                "steps_json",
                "updated_at",
            ]
        )
    else:
        puzzle.save()

    payload = CachedSolvePayload.from_puzzle(puzzle)
    if puzzle.solution_status not in _UNRESOLVED_MODEL_STATUSES:
        set_cached_solution(payload)
    return payload


def get_or_create_puzzle(
    domain_puzzle: SudokuPuzzle,
    *,
    created_by: Any = None,
) -> tuple[Puzzle, bool]:
    """Validate and fetch or persist a canonical ``Puzzle`` record.

    Two structurally equivalent puzzles (for example, Killer puzzles with
    differently ordered cage arrays) produce the same canonical SHA-256 hash
    and resolve to the same persisted ``Puzzle`` record.

    Args:
        domain_puzzle: Immutable :class:`sudoku_engine.models.SudokuPuzzle`.
        created_by: Optional user model instance attributed when creating a new row.

    Returns:
        Tuple of ``(puzzle, created)`` where ``created`` is ``True`` only when a
        new database row was inserted.

    Raises:
        PuzzleValidationError: If ``domain_puzzle`` fails structural validation.
    """
    assert_valid_puzzle(domain_puzzle)
    canonical_hash = domain_puzzle.canonical_hash()
    existing = Puzzle.objects.filter(canonical_hash=canonical_hash).order_by("pk").first()
    if existing is not None:
        return existing, False

    puzzle = Puzzle.from_domain_puzzle(domain_puzzle, created_by=created_by)
    puzzle.save()
    return puzzle, True


def solve_or_enqueue(
    domain_puzzle: SudokuPuzzle,
    *,
    mode: str = SolveJob.Mode.SOLVE,
    sync_timeout_seconds: float | None = None,
    force_async: bool = False,
    created_by: Any = None,
) -> SolveDispatchResult:
    """Resolve a puzzle via Redis cache, PostgreSQL, bounded sync solve, or async queue.

    Lookup order:
    1. Validate ``domain_puzzle`` and compute its canonical SHA-256 digest.
    2. Ensure a canonical :class:`puzzles.models.Puzzle` record exists.
    3. Check Redis cache; return immediately on a mode-compatible hit.
    4. Check PostgreSQL; on a mode-compatible resolved record, warm Redis and return.
    5. Unless ``force_async`` is ``True``, run a bounded synchronous solve; persist
       and cache the outcome if it completes within budget.
    6. Otherwise create a pending :class:`puzzles.models.SolveJob` and schedule
       ``solve_puzzle_task`` via ``enqueue_on_commit``.

    Args:
        domain_puzzle: Immutable Classic or Killer ``SudokuPuzzle`` to solve.
        mode: Requested :class:`puzzles.models.SolveJob.Mode` value.
        sync_timeout_seconds: Optional override for the synchronous solve budget.
        force_async: When ``True``, bypass synchronous solving on cache/DB misses
            and enqueue a background job immediately.
        created_by: Optional user attributed when creating a new ``Puzzle`` record.

    Returns:
        :class:`SolveDispatchResult` describing the resolution source, canonical
        ``Puzzle`` record, optional ``SolveJob``, and optional ``CachedSolvePayload``.

    Raises:
        PuzzleValidationError: If ``domain_puzzle`` fails structural validation.
    """
    assert_valid_puzzle(domain_puzzle)
    canonical_hash = domain_puzzle.canonical_hash()
    puzzle, _created = get_or_create_puzzle(domain_puzzle, created_by=created_by)

    cached = get_cached_solution(canonical_hash)
    if cached is not None and _payload_satisfies_mode(
        mode=mode,
        solution_status=cached.solution_status,
        steps_json=cached.steps_json,
    ):
        logger.info(
            "Resolved puzzle from Redis solve cache",
            extra={
                "event": "solve_cache_hit",
                "canonical_hash": canonical_hash,
                "mode": mode,
                "source": "cache",
                "solution_status": cached.solution_status,
            },
        )
        return SolveDispatchResult(
            puzzle=puzzle,
            source="cache",
            solve_job=None,
            cached_payload=cached,
        )

    if _payload_satisfies_mode(
        mode=mode,
        solution_status=puzzle.solution_status,
        steps_json=puzzle.steps_json if isinstance(puzzle.steps_json, list) else [],
    ):
        payload = CachedSolvePayload.from_puzzle(puzzle)
        set_cached_solution(payload)
        logger.info(
            "Resolved puzzle from PostgreSQL and warmed Redis cache",
            extra={
                "event": "solve_database_hit",
                "canonical_hash": canonical_hash,
                "mode": mode,
                "source": "database",
                "solution_status": payload.solution_status,
            },
        )
        return SolveDispatchResult(
            puzzle=puzzle,
            source="database",
            solve_job=None,
            cached_payload=payload,
        )

    if not force_async:
        budget = (
            _get_sync_budget_seconds()
            if sync_timeout_seconds is None
            else max(0.0, float(sync_timeout_seconds))
        )
        solve_result = solve_puzzle(domain_puzzle, max_solutions=2, timeout_seconds=budget)
        if solve_result.status is not SolveStatus.TIMEOUT:
            payload = apply_solve_outcome_to_puzzle(
                puzzle,
                solve_result=solve_result,
                include_steps=(mode == SolveJob.Mode.STEPS),
            )
            logger.info(
                "Resolved puzzle via bounded synchronous solver fast path",
                extra={
                    "event": "solve_sync_fast_path",
                    "canonical_hash": canonical_hash,
                    "mode": mode,
                    "source": "sync",
                    "solution_status": payload.solution_status,
                    "elapsed_ms": round(solve_result.telemetry.elapsed_ms, 3),
                },
            )
            return SolveDispatchResult(
                puzzle=puzzle,
                source="sync",
                solve_job=None,
                cached_payload=payload,
            )

    from config.logging_utils import DEFAULT_CORRELATION_ID, get_correlation_id
    from puzzles.tasks import enqueue_on_commit, solve_puzzle_task

    solve_job = SolveJob.objects.create(
        puzzle=puzzle,
        mode=mode,
        status=SolveJob.Status.PENDING,
    )
    enqueue_kwargs: dict[str, Any] = {"solve_job_id": solve_job.pk}
    active_correlation_id = get_correlation_id()
    if active_correlation_id != DEFAULT_CORRELATION_ID:
        enqueue_kwargs["correlation_id"] = active_correlation_id
    enqueue_on_commit(solve_puzzle_task, **enqueue_kwargs)
    logger.info(
        "Dispatched puzzle solve to background solver queue",
        extra={
            "event": "solve_async_handoff",
            "canonical_hash": canonical_hash,
            "mode": mode,
            "source": "async",
            "solve_job_id": solve_job.pk,
            "job_token": solve_job.job_token,
            "force_async": force_async,
        },
    )
    return SolveDispatchResult(
        puzzle=puzzle,
        source="async",
        solve_job=solve_job,
        cached_payload=None,
    )
