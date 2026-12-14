"""Comprehensive integration and model tests for the ``/api/v1/`` public JSON REST API."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, override_settings

from api.models import KEY_PREFIX_LENGTH, RAW_KEY_PREFIX, APIKey
from api.problem import PROBLEM_JSON_CONTENT_TYPE
from puzzles.models import Puzzle, SolveJob
from puzzles.services.solver_service import grid_to_string
from sudoku_engine.exceptions import SolverTimeoutError
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
)

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b", re.IGNORECASE)
_INLINE_STYLE_ATTR_RE = re.compile(r"\sstyle\s*=", re.IGNORECASE)
_INLINE_EVENT_ATTR_RE = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after every test."""
    cache.clear()
    yield
    cache.clear()


def _assert_problem_json(
    response: Any,
    *,
    expected_status: int,
    expect_errors: bool = False,
) -> dict[str, Any]:
    """Assert that ``response`` is a valid RFC 9457 ``application/problem+json`` error.

    Args:
        response: Django test client HTTP response.
        expected_status: Expected HTTP status code.
        expect_errors: When ``True``, assert a non-empty ``errors`` list is present.

    Returns:
        Decoded JSON problem-details dictionary.
    """
    assert response.status_code == expected_status
    assert response["Content-Type"].startswith(PROBLEM_JSON_CONTENT_TYPE)
    body: dict[str, Any] = response.json()
    assert isinstance(body.get("type"), str) and body["type"]
    assert isinstance(body.get("title"), str) and body["title"]
    assert body.get("status") == expected_status
    assert isinstance(body.get("detail"), str) and body["detail"]
    if expect_errors:
        assert isinstance(body.get("errors"), list) and len(body["errors"]) >= 1
    return body


def _assert_csp_safe(html: str) -> None:
    """Assert that rendered HTML has zero executable inline scripts, styles, or handlers.

    Args:
        html: Rendered HTML document string.
    """
    for match in _SCRIPT_TAG_RE.finditer(html):
        attrs = match.group(1)
        is_external = "src=" in attrs
        is_json_data = 'type="application/json"' in attrs or "type='application/json'" in attrs
        assert is_external or is_json_data, f"Unsafe inline <script> tag found: <script{attrs}>"

    assert _STYLE_TAG_RE.search(html) is None
    assert _INLINE_STYLE_ATTR_RE.search(html) is None
    assert _INLINE_EVENT_ATTR_RE.search(html) is None


def _classic_payload(grid_str: str | None = None, **extra: object) -> dict[str, object]:
    """Build a JSON payload for a Classic Sudoku puzzle.

    Args:
        grid_str: Optional 81-character grid string (defaults to ``CLASSIC_EASY``).
        **extra: Optional extra top-level keys such as ``mode`` or ``force_async``.

    Returns:
        JSON-serializable Classic Sudoku request payload.
    """
    return {
        "variant": "classic",
        "grid": CLASSIC_EASY.to_string() if grid_str is None else grid_str,
        "cages": [],
        **extra,
    }


def _killer_payload(**extra: object) -> dict[str, object]:
    """Build a JSON payload for the verified zero-given Killer Easy fixture.

    Args:
        **extra: Optional extra top-level keys such as ``mode`` or ``force_async``.

    Returns:
        JSON-serializable Killer Sudoku request payload.
    """
    return {
        "variant": "killer",
        "grid": KILLER_EASY_ZERO_GIVENS.to_string(),
        "cages": [cage.to_dict() for cage in KILLER_EASY_ZERO_GIVENS.cages],
        "require_full_cage_coverage": True,
        **extra,
    }


def _create_user(username: str = "api_user") -> Any:
    """Create and persist a Django user for API key tests.

    Args:
        username: Unique username for the created user.

    Returns:
        Persisted user model instance.
    """
    user_model = get_user_model()
    return user_model.objects.create_user(username=username, email=f"{username}@example.com")


# ---------------------------------------------------------------------------
# POST /api/v1/solve/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_solve_classic_sync_fast_path(client: Client) -> None:
    """Verify POST /api/v1/solve/ solves Classic Sudoku synchronously with HTTP 200."""
    response = client.post(
        "/api/v1/solve/",
        data=json.dumps(_classic_payload()),
        content_type="application/json",
    )

    assert response.status_code == 200
    assert "X-RateLimit-Limit" in response
    assert "X-RateLimit-Remaining" in response
    data = response.json()
    assert data["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert data["solution"] == grid_to_string(CLASSIC_EASY_SOLUTION)
    assert data["canonical_hash"] == CLASSIC_EASY.canonical_hash()
    assert data["source"] in {"sync", "cache", "database"}


@pytest.mark.django_db
def test_solve_killer_sync_fast_path(client: Client) -> None:
    """Verify POST /api/v1/solve/ solves Killer Sudoku synchronously with HTTP 200."""
    response = client.post(
        "/api/v1/solve/",
        data=json.dumps(_killer_payload()),
        content_type="application/json",
    )

    assert response.status_code == 200
    data = response.json()
    assert data["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert data["solution"] == grid_to_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)
    assert data["canonical_hash"] == KILLER_EASY_ZERO_GIVENS.canonical_hash()


@pytest.mark.django_db
def test_solve_force_async_returns_202_with_job_token_and_status_url(client: Client) -> None:
    """Verify POST /api/v1/solve/ with force_async=true returns 202, job_token, and status_url."""
    response = client.post(
        "/api/v1/solve/",
        data=json.dumps(_classic_payload(force_async=True)),
        content_type="application/json",
    )

    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "pending"
    assert isinstance(data["job_token"], str) and data["job_token"]
    assert data["status_url"] == f"/api/v1/jobs/{data['job_token']}/"
    assert SolveJob.objects.filter(job_token=data["job_token"]).exists()


@pytest.mark.django_db
def test_solve_invalid_payload_returns_400_problem_json(client: Client) -> None:
    """Verify POST /api/v1/solve/ returns HTTP 400 RFC 9457 problem+json for invalid puzzles."""
    response = client.post(
        "/api/v1/solve/",
        data=json.dumps({"variant": "classic", "grid": "123", "cages": []}),
        content_type="application/json",
    )
    _assert_problem_json(response, expected_status=400, expect_errors=True)

    malformed = client.post(
        "/api/v1/solve/",
        data="{not-json",
        content_type="application/json",
    )
    _assert_problem_json(malformed, expected_status=400)


@pytest.mark.django_db
@override_settings(MAX_PUZZLE_PAYLOAD_BYTES=128)
def test_solve_oversized_payload_returns_413_problem_json(client: Client) -> None:
    """Verify POST /api/v1/solve/ enforces the payload guard with HTTP 413 problem+json."""
    oversized = json.dumps({"variant": "classic", "grid": "0" * 81, "pad": "x" * 256})
    response = client.post(
        "/api/v1/solve/",
        data=oversized,
        content_type="application/json",
    )
    _assert_problem_json(response, expected_status=413)


@pytest.mark.django_db
@override_settings(API_ANONYMOUS_RATE_LIMIT=2)
def test_solve_anonymous_rate_limit_returns_429_problem_json(client: Client) -> None:
    """Verify anonymous callers receive HTTP 429 problem+json and Retry-After once capped."""
    payload = json.dumps(_classic_payload())
    first = client.post("/api/v1/solve/", data=payload, content_type="application/json")
    second = client.post("/api/v1/solve/", data=payload, content_type="application/json")
    third = client.post("/api/v1/solve/", data=payload, content_type="application/json")

    assert first.status_code == 200
    assert first["X-RateLimit-Limit"] == "2"
    assert first["X-RateLimit-Remaining"] == "1"
    assert second.status_code == 200
    assert second["X-RateLimit-Remaining"] == "0"

    _assert_problem_json(third, expected_status=429)
    assert int(third["Retry-After"]) >= 1
    assert third["X-RateLimit-Limit"] == "2"
    assert third["X-RateLimit-Remaining"] == "0"


@pytest.mark.django_db
def test_solve_method_not_allowed_returns_405_problem_json(client: Client) -> None:
    """Verify GET /api/v1/solve/ returns HTTP 405 RFC 9457 problem+json with Allow header."""
    response = client.get("/api/v1/solve/")
    _assert_problem_json(response, expected_status=405)
    assert response["Allow"] == "POST"


# ---------------------------------------------------------------------------
# GET /api/v1/jobs/<job_token>/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_job_status_pending_returns_200(client: Client) -> None:
    """Verify GET /api/v1/jobs/<token>/ returns pending status for an unfinished job."""
    enqueue_resp = client.post(
        "/api/v1/solve/",
        data=json.dumps(_classic_payload(force_async=True)),
        content_type="application/json",
    )
    assert enqueue_resp.status_code == 202
    status_url = enqueue_resp.json()["status_url"]

    poll_resp = client.get(status_url)
    assert poll_resp.status_code == 200
    data = poll_resp.json()
    assert data["status"] == SolveJob.Status.PENDING
    assert data["is_terminal"] is False
    assert "result" not in data


@pytest.mark.django_db
def test_job_status_succeeded_includes_solution_result(client: Client) -> None:
    """Verify GET /api/v1/jobs/<token>/ returns solved puzzle payload when succeeded."""
    solution_str = grid_to_string(CLASSIC_EASY_SOLUTION)
    puzzle = Puzzle.objects.create(
        variant=Puzzle.Variant.CLASSIC,
        givens=CLASSIC_EASY.to_string(),
        cages_json=[],
        canonical_hash=CLASSIC_EASY.canonical_hash(),
        solution=solution_str,
        solution_status=Puzzle.SolutionStatus.SOLVED_UNIQUE,
        difficulty_tier=Puzzle.DifficultyTier.EASY,
        difficulty_score=15,
        steps_json=[],
    )
    job = SolveJob.objects.create(
        puzzle=puzzle,
        mode=SolveJob.Mode.SOLVE,
        status=SolveJob.Status.SUCCEEDED,
        duration_ms=4.2,
    )

    response = client.get(f"/api/v1/jobs/{job.job_token}/")
    assert response.status_code == 200
    data = response.json()
    assert data["job_token"] == job.job_token
    assert data["status"] == SolveJob.Status.SUCCEEDED
    assert data["is_terminal"] is True
    assert data["result"]["slug"] == puzzle.slug
    assert data["result"]["solution"] == solution_str
    assert data["result"]["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE


def _create_failed_job(*, status: str, error_message: str) -> SolveJob:
    """Create a terminal solve job with the given status and stored error text.

    Args:
        status: ``SolveJob.Status`` value to assign.
        error_message: Raw error text stored on the job.

    Returns:
        The persisted :class:`SolveJob`.
    """
    puzzle = Puzzle.objects.create(
        variant=Puzzle.Variant.CLASSIC,
        givens=CLASSIC_EASY.to_string(),
        cages_json=[],
        canonical_hash=CLASSIC_EASY.canonical_hash(),
    )
    return SolveJob.objects.create(
        puzzle=puzzle,
        mode=SolveJob.Mode.SOLVE,
        status=status,
        error_message=error_message,
        duration_ms=1.0,
    )


@pytest.mark.django_db
def test_job_status_failed_hides_raw_exception_text(client: Client) -> None:
    """Verify raw exception text stored on a failed job is not exposed by the API."""
    leaked = "FileNotFoundError: /srv/app/secret/path.py line 42"
    job = _create_failed_job(status=SolveJob.Status.FAILED, error_message=leaked)

    response = client.get(f"/api/v1/jobs/{job.job_token}/")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == SolveJob.Status.FAILED
    assert data["error_message"] == "Solve job failed due to an internal error."
    assert "/srv/app" not in response.content.decode()


@pytest.mark.django_db
def test_job_status_timeout_with_unknown_text_returns_generic_timeout(client: Client) -> None:
    """Verify an unrecognised timeout error is replaced with the generic timeout message."""
    job = _create_failed_job(status=SolveJob.Status.TIMEOUT, error_message="internal detail")

    response = client.get(f"/api/v1/jobs/{job.job_token}/")
    assert response.status_code == 200
    assert response.json()["error_message"] == "Solver exceeded time budget."


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "message"),
    [
        (SolveJob.Status.TIMEOUT, "Solver exceeded time budget."),
        (SolveJob.Status.FAILED, "Concurrent background job limit exceeded."),
    ],
)
def test_job_status_passes_through_known_safe_messages(
    client: Client, status: str, message: str
) -> None:
    """Verify application-authored job error messages are returned unchanged.

    Args:
        client: Django test client.
        status: Job status to create.
        message: Known safe error message stored on the job.
    """
    job = _create_failed_job(status=status, error_message=message)

    response = client.get(f"/api/v1/jobs/{job.job_token}/")
    assert response.status_code == 200
    assert response.json()["error_message"] == message


@pytest.mark.django_db
def test_job_status_without_error_returns_empty_message(client: Client) -> None:
    """Verify a job with no stored error reports an empty ``error_message``."""
    job = _create_failed_job(status=SolveJob.Status.RUNNING, error_message="")

    response = client.get(f"/api/v1/jobs/{job.job_token}/")
    assert response.status_code == 200
    assert response.json()["error_message"] == ""


@pytest.mark.django_db
def test_job_status_unknown_token_returns_404_problem_json(client: Client) -> None:
    """Verify GET /api/v1/jobs/<unknown>/ returns HTTP 404 RFC 9457 problem+json."""
    response = client.get("/api/v1/jobs/nonexistent-job-token-xyz/")
    _assert_problem_json(response, expected_status=404)


# ---------------------------------------------------------------------------
# POST /api/v1/validate/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_validate_valid_classic_and_killer_puzzles(client: Client) -> None:
    """Verify POST /api/v1/validate/ confirms valid Classic and Killer payloads with hashes."""
    classic_resp = client.post(
        "/api/v1/validate/",
        data=json.dumps(_classic_payload()),
        content_type="application/json",
    )
    assert classic_resp.status_code == 200
    classic_data = classic_resp.json()
    assert classic_data["valid"] is True
    assert classic_data["variant"] == "classic"
    assert classic_data["canonical_hash"] == CLASSIC_EASY.canonical_hash()
    assert classic_data["errors"] == []

    killer_resp = client.post(
        "/api/v1/validate/",
        data=json.dumps(_killer_payload()),
        content_type="application/json",
    )
    assert killer_resp.status_code == 200
    killer_data = killer_resp.json()
    assert killer_data["valid"] is True
    assert killer_data["variant"] == "killer"
    assert killer_data["canonical_hash"] == KILLER_EASY_ZERO_GIVENS.canonical_hash()
    assert killer_data["errors"] == []


@pytest.mark.django_db
def test_validate_invalid_classic_and_killer_puzzles(client: Client) -> None:
    """Verify POST /api/v1/validate/ reports valid=False and errors for invalid puzzles."""
    duplicate_row_grid = "55" + "0" * 79
    classic_resp = client.post(
        "/api/v1/validate/",
        data=json.dumps({"variant": "classic", "grid": duplicate_row_grid, "cages": []}),
        content_type="application/json",
    )
    assert classic_resp.status_code == 200
    classic_data = classic_resp.json()
    assert classic_data["valid"] is False
    assert classic_data["canonical_hash"] is None
    assert len(classic_data["errors"]) >= 1

    killer_resp = client.post(
        "/api/v1/validate/",
        data=json.dumps(
            {
                "variant": "killer",
                "grid": "0" * 81,
                "cages": [{"cells": [[0, 0], [0, 1]], "target_sum": 99}],
                "require_full_cage_coverage": True,
            }
        ),
        content_type="application/json",
    )
    assert killer_resp.status_code == 200
    killer_data = killer_resp.json()
    assert killer_data["valid"] is False
    assert killer_data["canonical_hash"] is None
    assert len(killer_data["errors"]) >= 1


# ---------------------------------------------------------------------------
# POST /api/v1/hints/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_hints_returns_next_logical_deduction_step(client: Client) -> None:
    """Verify POST /api/v1/hints/ returns a structured next logical hint for an unsolved board."""
    response = client.post(
        "/api/v1/hints/",
        data=json.dumps(_classic_payload()),
        content_type="application/json",
    )

    assert response.status_code == 200
    data = response.json()
    assert data["solved"] is False
    assert isinstance(data["hint"], dict)
    assert isinstance(data["technique"], str) and data["technique"]
    assert isinstance(data["explanation"], str) and data["explanation"]
    assert data["placements"] or data["eliminations"]


@pytest.mark.django_db
def test_hints_returns_solved_true_for_completed_board(client: Client) -> None:
    """Verify POST /api/v1/hints/ returns hint=None and solved=True on an already-solved board."""
    response = client.post(
        "/api/v1/hints/",
        data=json.dumps(_classic_payload(grid_str=grid_to_string(CLASSIC_EASY_SOLUTION))),
        content_type="application/json",
    )

    assert response.status_code == 200
    data = response.json()
    assert data["solved"] is True
    assert data["hint"] is None


# ---------------------------------------------------------------------------
# GET /api/v1/killer/combinations/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_killer_combinations_valid_filtering(client: Client) -> None:
    """Verify GET /api/v1/killer/combinations/ filters cage combinations by include and exclude."""
    response = client.get("/api/v1/killer/combinations/?size=3&sum=15&include=2&exclude=9")

    assert response.status_code == 200
    data = response.json()
    assert data["size"] == 3
    assert data["sum"] == 15
    assert data["include"] == [2]
    assert data["exclude"] == [9]
    assert data["count"] == len(data["combinations"])
    assert data["count"] > 0
    for combo in data["combinations"]:
        assert len(combo) == 3
        assert sum(combo) == 15
        assert 2 in combo
        assert 9 not in combo


@pytest.mark.django_db
def test_killer_combinations_invalid_query_returns_400_problem_json(client: Client) -> None:
    """Verify GET /api/v1/killer/combinations/ returns HTTP 400 problem+json on bad parameters."""
    missing = client.get("/api/v1/killer/combinations/")
    _assert_problem_json(missing, expected_status=400, expect_errors=True)

    out_of_range = client.get("/api/v1/killer/combinations/?size=12&sum=99")
    _assert_problem_json(out_of_range, expected_status=400, expect_errors=True)

    bad_digit = client.get("/api/v1/killer/combinations/?size=2&sum=10&include=0,abc")
    _assert_problem_json(bad_digit, expected_status=400, expect_errors=True)


# ---------------------------------------------------------------------------
# POST /api/v1/generate/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_generate_classic_puzzle_returns_valid_bundle(client: Client) -> None:
    """Verify POST /api/v1/generate/ produces a valid, uniquely solvable Classic puzzle."""
    response = client.post(
        "/api/v1/generate/",
        data=json.dumps({"variant": "classic", "difficulty": "easy", "symmetric": True, "seed": 7}),
        content_type="application/json",
    )

    assert response.status_code == 200
    data = response.json()
    assert data["variant"] == "classic"
    assert data["difficulty"] == "easy"
    assert isinstance(data["difficulty_score"], int)
    assert len(data["grid"]) == 81
    assert data["cages"] == []
    assert len(data["solution"]) == 81
    assert "0" not in data["solution"]
    assert isinstance(data["canonical_hash"], str) and len(data["canonical_hash"]) == 64


@pytest.mark.django_db
def test_generate_killer_puzzle_returns_valid_bundle(client: Client) -> None:
    """Verify POST /api/v1/generate/ produces a valid, full-coverage Killer Sudoku puzzle."""
    response = client.post(
        "/api/v1/generate/",
        data=json.dumps({"variant": "killer", "difficulty": "easy", "seed": 42}),
        content_type="application/json",
    )

    assert response.status_code == 200
    data = response.json()
    assert data["variant"] == "killer"
    assert data["difficulty"] == "easy"
    assert isinstance(data["difficulty_score"], int)
    assert len(data["grid"]) == 81
    assert isinstance(data["cages"], list) and len(data["cages"]) > 0
    assert sum(cage["target_sum"] for cage in data["cages"]) == 405
    assert len(data["solution"]) == 81
    assert "0" not in data["solution"]


@pytest.mark.django_db
def test_generate_invalid_parameters_returns_400_problem_json(client: Client) -> None:
    """Verify POST /api/v1/generate/ rejects unknown variant or difficulty with HTTP 400."""
    response = client.post(
        "/api/v1/generate/",
        data=json.dumps({"variant": "hyper", "difficulty": "impossible", "seed": "bad"}),
        content_type="application/json",
    )
    _assert_problem_json(response, expected_status=400, expect_errors=True)


# ---------------------------------------------------------------------------
# Exception details must never leak into problem responses (CodeQL alert #1)
# ---------------------------------------------------------------------------

_INTERNAL_EXCEPTION_TEXT = "internal-only-detail /srv/app/engine.py line 42"


@pytest.mark.django_db
def test_killer_combinations_out_of_range_reports_field_errors(client: Client) -> None:
    """Verify out-of-range size and sum are rejected by the view with per-field errors."""
    response = client.get("/api/v1/killer/combinations/?size=12&sum=99")
    body = _assert_problem_json(response, expected_status=400, expect_errors=True)

    assert any("'size'" in error for error in body["errors"])
    assert any("'sum'" in error for error in body["errors"])


@pytest.mark.django_db
def test_killer_combinations_engine_value_error_is_not_exposed(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an engine ValueError yields a generic 400 without the exception text."""

    def _raise(*args: object, **kwargs: object) -> tuple[tuple[int, ...], ...]:
        """Simulate the engine rejecting parameters with an internal message."""
        raise ValueError(_INTERNAL_EXCEPTION_TEXT)

    monkeypatch.setattr("api.views.get_cage_combinations", _raise)
    response = client.get("/api/v1/killer/combinations/?size=2&sum=5")

    _assert_problem_json(response, expected_status=400)
    assert _INTERNAL_EXCEPTION_TEXT not in response.content.decode()


@pytest.mark.django_db
def test_generate_timeout_is_not_exposed(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a generation timeout yields a generic 504 without the exception text."""

    def _raise(*args: object, **kwargs: object) -> object:
        """Simulate the generator timing out with an internal message."""
        raise SolverTimeoutError(_INTERNAL_EXCEPTION_TEXT)

    monkeypatch.setattr("api.views.generate_classic_puzzle", _raise)
    response = client.post(
        "/api/v1/generate/",
        data=json.dumps({"variant": "classic", "difficulty": "easy"}),
        content_type="application/json",
    )

    _assert_problem_json(response, expected_status=504)
    assert _INTERNAL_EXCEPTION_TEXT not in response.content.decode()


@pytest.mark.django_db
def test_generate_engine_value_error_is_not_exposed(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a generator ValueError yields a generic 400 without the exception text."""

    def _raise(*args: object, **kwargs: object) -> object:
        """Simulate the generator rejecting parameters with an internal message."""
        raise ValueError(_INTERNAL_EXCEPTION_TEXT)

    monkeypatch.setattr("api.views.generate_killer_puzzle", _raise)
    response = client.post(
        "/api/v1/generate/",
        data=json.dumps({"variant": "killer", "difficulty": "easy"}),
        content_type="application/json",
    )

    _assert_problem_json(response, expected_status=400)
    assert _INTERNAL_EXCEPTION_TEXT not in response.content.decode()


# ---------------------------------------------------------------------------
# GET /api/v1/openapi.json & GET /api/v1/docs/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_openapi_json_serves_valid_openapi_3_1_schema_covering_all_6_paths(
    client: Client,
) -> None:
    """Verify GET /api/v1/openapi.json returns OpenAPI 3.1.0 covering all 6 API endpoints."""
    response = client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["openapi"] == "3.1.0"
    assert "info" in schema
    assert "components" in schema
    assert "ProblemDetails" in schema["components"]["schemas"]
    assert "BearerAuth" in schema["components"]["securitySchemes"]
    assert "ApiKeyHeader" in schema["components"]["securitySchemes"]

    expected_paths = {
        "/solve/",
        "/jobs/{job_token}/",
        "/validate/",
        "/hints/",
        "/killer/combinations/",
        "/generate/",
    }
    assert expected_paths.issubset(set(schema["paths"].keys()))


@pytest.mark.django_db
def test_docs_page_renders_200_and_passes_strict_csp(client: Client) -> None:
    """Verify GET /api/v1/docs/ returns HTTP 200 with strict CSP compliance and API links."""
    response = client.get("/api/v1/docs/")

    assert response.status_code == 200
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)
    assert "/api/v1/openapi.json" in html
    assert "/api/v1/solve/" in html
    assert "/api/v1/jobs/" in html
    assert "/api/v1/validate/" in html
    assert "/api/v1/hints/" in html
    assert "/api/v1/killer/combinations/" in html
    assert "/api/v1/generate/" in html
    assert "application/problem+json" in html


# ---------------------------------------------------------------------------
# APIKey model, authentication, revocation, and tiered Redis rate limiting
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_api_key_never_stores_raw_key_and_authenticates_and_revokes() -> None:
    """Verify APIKey hashes keys with salt, updates last_used_at, and rejects after revoke."""
    user = _create_user("key_owner")
    api_key, raw_key = APIKey.create_for_user(user=user, name="CI Bot", rate_limit_per_min=150)

    assert raw_key.startswith(RAW_KEY_PREFIX)
    assert api_key.key_prefix == raw_key[:KEY_PREFIX_LENGTH]
    assert len(api_key.key_hash) == 64
    assert api_key.key_hash != raw_key
    assert raw_key not in api_key.key_hash
    assert raw_key not in api_key.key_salt
    assert api_key.last_used_at is None

    reloaded = APIKey.objects.get(pk=api_key.pk)
    assert raw_key not in (reloaded.name, reloaded.key_prefix, reloaded.key_salt, reloaded.key_hash)

    authenticated = APIKey.authenticate(raw_key)
    assert authenticated is not None
    assert authenticated.pk == api_key.pk
    assert authenticated.last_used_at is not None

    assert APIKey.authenticate(f"{raw_key}tampered") is None
    assert APIKey.authenticate("invalid") is None

    api_key.revoke()
    assert APIKey.objects.get(pk=api_key.pk).is_revoked is True
    assert APIKey.authenticate(raw_key) is None


@pytest.mark.django_db
def test_revoked_and_malformed_api_keys_return_401_problem_json(client: Client) -> None:
    """Verify revoked, unknown, and malformed API key headers return HTTP 401 problem+json."""
    user = _create_user("revoked_owner")
    api_key, raw_key = APIKey.create_for_user(user=user, name="Revokable")

    ok_bearer = client.get(
        "/api/v1/killer/combinations/?size=2&sum=5",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert ok_bearer.status_code == 200

    ok_header = client.get(
        "/api/v1/killer/combinations/?size=2&sum=5",
        headers={"X-API-Key": raw_key},
    )
    assert ok_header.status_code == 200

    api_key.revoke()
    revoked_resp = client.get(
        "/api/v1/killer/combinations/?size=2&sum=5",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    _assert_problem_json(revoked_resp, expected_status=401)

    malformed_resp = client.get(
        "/api/v1/killer/combinations/?size=2&sum=5",
        headers={"Authorization": "Basic dXNlcjpwYXNz"},
    )
    _assert_problem_json(malformed_resp, expected_status=401)


@pytest.mark.django_db
@override_settings(API_ANONYMOUS_RATE_LIMIT=2)
def test_api_key_grants_higher_rate_limit_tier_than_anonymous(client: Client) -> None:
    """Verify authenticated APIKey callers receive a higher Redis rate-limit cap than anonymous."""
    user = _create_user("pro_tier_user")
    _api_key, raw_key = APIKey.create_for_user(user=user, name="Pro Key", rate_limit_per_min=5)
    url = "/api/v1/killer/combinations/?size=2&sum=5"

    # Anonymous tier is capped at 2 requests/minute.
    assert client.get(url).status_code == 200
    assert client.get(url).status_code == 200
    anon_blocked = client.get(url)
    _assert_problem_json(anon_blocked, expected_status=429)

    # Authenticated APIKey tier allows 5 requests/minute in its own bucket.
    auth_headers = {"Authorization": f"Bearer {raw_key}"}
    for expected_remaining in (4, 3, 2, 1, 0):
        resp = client.get(url, headers=auth_headers)
        assert resp.status_code == 200
        assert resp["X-RateLimit-Limit"] == "5"
        assert resp["X-RateLimit-Remaining"] == str(expected_remaining)

    key_blocked = client.get(url, headers=auth_headers)
    _assert_problem_json(key_blocked, expected_status=429)
    assert key_blocked["X-RateLimit-Limit"] == "5"
    assert key_blocked["X-RateLimit-Remaining"] == "0"
