"""Integration tests for solver workspace, solve, job polling, hint, and calculator views."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client, override_settings

from puzzles.models import Puzzle, SolveJob
from puzzles.presets import get_sample_presets
from puzzles.services.solver_service import grid_to_string
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    CLASSIC_MULTI_SOLUTION,
    CLASSIC_UNSOLVABLE,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
)

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b", re.IGNORECASE)
_INLINE_STYLE_ATTR_RE = re.compile(r"\sstyle\s*=", re.IGNORECASE)
_INLINE_EVENT_ATTR_RE = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
_JSON_SCRIPT_RE_TEMPLATE = (
    r'<script\b[^>]*id="{script_id}"[^>]*type="application/json"[^>]*>(.*?)</script>'
)


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after each test."""
    cache.clear()
    yield
    cache.clear()


def _assert_csp_safe(html: str) -> None:
    """Assert that rendered HTML contains zero CSP-violating inline scripts, styles, or handlers.

    ``<script type="application/json">`` data blocks emitted by Django's
    ``json_script`` filter are non-executable and permitted.

    Args:
        html: Rendered HTML document or partial fragment.
    """
    for match in _SCRIPT_TAG_RE.finditer(html):
        attrs = match.group(1)
        is_external = "src=" in attrs
        is_json_data = 'type="application/json"' in attrs or "type='application/json'" in attrs
        assert is_external or is_json_data, f"Unsafe inline <script> tag found: <script{attrs}>"

    assert _STYLE_TAG_RE.search(html) is None
    assert _INLINE_STYLE_ATTR_RE.search(html) is None
    assert _INLINE_EVENT_ATTR_RE.search(html) is None


def _extract_json_script(html: str, script_id: str) -> Any:
    """Extract and parse a ``json_script`` payload from rendered HTML.

    Args:
        html: Rendered HTML document or partial fragment.
        script_id: Value of the ``id`` attribute on the JSON script tag.

    Returns:
        Decoded Python object parsed from the embedded JSON script element.
    """
    pattern = re.compile(
        _JSON_SCRIPT_RE_TEMPLATE.format(script_id=re.escape(script_id)),
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(html)
    assert match is not None, f"Expected <script id='{script_id}' type='application/json'> in HTML."
    return json.loads(match.group(1))


def _classic_payload(grid_str: str, **extra: object) -> dict[str, object]:
    """Build a JSON request payload for a Classic Sudoku puzzle.

    Args:
        grid_str: 81-character grid string of digits ``0-9``.
        **extra: Additional top-level keys (such as ``mode`` or ``force_async``).

    Returns:
        JSON-serializable request body dictionary.
    """
    return {"variant": "classic", "grid": grid_str, "cages": [], **extra}


def _killer_payload(**extra: object) -> dict[str, object]:
    """Build a JSON request payload for the verified zero-given Killer Easy fixture.

    Args:
        **extra: Additional top-level keys (such as ``mode`` or ``force_async``).

    Returns:
        JSON-serializable request body dictionary.
    """
    return {
        "variant": "killer",
        "grid": KILLER_EASY_ZERO_GIVENS.to_string(),
        "cages": [cage.to_dict() for cage in KILLER_EASY_ZERO_GIVENS.cages],
        "require_full_cage_coverage": True,
        **extra,
    }


# ---------------------------------------------------------------------------
# Workspace shell (GET /solver/)
# ---------------------------------------------------------------------------


def test_workspace_renders_full_shell_presets_and_strict_csp(client: Client) -> None:
    """Verify GET /solver/ renders presets via json_script, default combos, and strict CSP."""
    response = client.get("/solver/")
    assert response.status_code == 200
    html = response.content.decode("utf-8")

    _assert_csp_safe(html)
    csp_header = response.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp_header
    assert "'unsafe-inline'" not in csp_header

    assert "data-sudoku-workspace" in html
    assert "data-sudoku-grid" in html
    assert "data-killer-controls" in html
    assert "data-combination-drawer" in html
    assert 'id="toast-region"' in html
    assert "1 + 2" in html

    presets = _extract_json_script(html, "puzzle-presets-data")
    expected_presets = get_sample_presets()
    assert len(presets) == len(expected_presets)
    preset_ids = {item["id"] for item in presets}
    assert {"classic-easy", "classic-hard", "killer-easy", "killer-hard"}.issubset(preset_ids)


# ---------------------------------------------------------------------------
# Solve endpoint (POST /solve/)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_solve_view_classic_sync_fast_path_and_cache_hit(client: Client) -> None:
    """Verify POST /solve/ resolves Classic Sudoku synchronously and caches subsequent hits."""
    payload = _classic_payload(CLASSIC_EASY.to_string())

    first = client.post(
        "/solve/",
        data=json.dumps(payload),
        content_type="application/json",
        headers={"X-Partial-Request": "true"},
    )
    assert first.status_code == 200
    first_html = first.content.decode("utf-8")
    _assert_csp_safe(first_html)
    assert "<!DOCTYPE html>" not in first_html
    assert "Unique Solution" in first_html
    assert "via sync" in first_html

    solve_data = _extract_json_script(first_html, "solve-payload-data")
    assert solve_data["solution_status"] == Puzzle.SolutionStatus.SOLVED_UNIQUE
    assert solve_data["solution"] == grid_to_string(CLASSIC_EASY_SOLUTION)

    second = client.post(
        "/solve/",
        data=json.dumps(payload),
        content_type="application/json",
        headers={"X-Partial-Request": "true"},
    )
    assert second.status_code == 200
    second_html = second.content.decode("utf-8")
    _assert_csp_safe(second_html)
    assert "via cache" in second_html


@pytest.mark.django_db
def test_solve_view_killer_sync_fast_path(client: Client) -> None:
    """Verify POST /solve/ resolves a verified Killer Sudoku puzzle with exact solution."""
    response = client.post(
        "/solve/",
        data=json.dumps(_killer_payload()),
        content_type="application/json",
        headers={"X-Partial-Request": "true"},
    )
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)
    assert "Unique Solution" in html

    solve_data = _extract_json_script(html, "solve-payload-data")
    assert solve_data["solution"] == grid_to_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)


@pytest.mark.django_db
def test_solve_view_multi_solution_and_unsolvable(client: Client) -> None:
    """Verify POST /solve/ distinguishes multiple-solution and unsolvable puzzles."""
    multi_resp = client.post(
        "/solve/",
        data=json.dumps(_classic_payload(CLASSIC_MULTI_SOLUTION.to_string())),
        content_type="application/json",
    )
    assert multi_resp.status_code == 200
    multi_html = multi_resp.content.decode("utf-8")
    _assert_csp_safe(multi_html)
    assert "Multiple Solutions Found" in multi_html
    multi_data = _extract_json_script(multi_html, "solve-payload-data")
    assert multi_data["solution"] is not None
    assert multi_data["second_solution"] is not None

    unsolvable_resp = client.post(
        "/solve/",
        data=json.dumps(_classic_payload(CLASSIC_UNSOLVABLE.to_string())),
        content_type="application/json",
    )
    assert unsolvable_resp.status_code == 200
    unsolvable_html = unsolvable_resp.content.decode("utf-8")
    _assert_csp_safe(unsolvable_html)
    assert "Unsolvable" in unsolvable_html
    unsolvable_data = _extract_json_script(unsolvable_html, "solve-payload-data")
    assert unsolvable_data["solution"] is None


@pytest.mark.django_db
def test_solve_view_force_async_returns_202_job_pending(client: Client) -> None:
    """Verify POST /solve/ with force_async=True returns HTTP 202 and #job_pending partial."""
    payload = _classic_payload(CLASSIC_EASY.to_string(), force_async=True)
    response = client.post(
        "/solve/",
        data=json.dumps(payload),
        content_type="application/json",
        headers={"X-Partial-Request": "true"},
    )
    assert response.status_code == 202
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)
    assert "data-job-pending" in html
    assert "data-poll-url=" in html
    assert "data-job-token=" in html
    assert SolveJob.objects.count() == 1


@pytest.mark.django_db
def test_solve_view_rejects_invalid_mode_malformed_and_oversized_payloads(client: Client) -> None:
    """Verify POST /solve/ returns 400 on invalid mode/JSON and 413 on oversized payloads."""
    bad_mode = client.post(
        "/solve/",
        data=json.dumps(_classic_payload(CLASSIC_EASY.to_string(), mode="invalid_mode")),
        content_type="application/json",
    )
    assert bad_mode.status_code == 400

    bad_json = client.post(
        "/solve/",
        data="{not-json",
        content_type="application/json",
    )
    assert bad_json.status_code == 400

    with override_settings(MAX_PUZZLE_PAYLOAD_BYTES=64):
        oversized = client.post(
            "/solve/",
            data=json.dumps(_classic_payload(CLASSIC_EASY.to_string())),
            content_type="application/json",
        )
    assert oversized.status_code == 413


@pytest.mark.django_db
def test_solve_view_enforces_rate_limits_with_retry_after(client: Client) -> None:
    """Verify POST /solve/ returns HTTP 429 and Retry-After when rate limits are exceeded."""
    payload = json.dumps(_classic_payload(CLASSIC_EASY.to_string()))
    with override_settings(SOLVE_RATE_LIMIT=1):
        first = client.post(
            "/solve/",
            data=payload,
            content_type="application/json",
            headers={"X-Partial-Request": "true"},
        )
        assert first.status_code == 200

        second = client.post(
            "/solve/",
            data=payload,
            content_type="application/json",
            headers={"X-Partial-Request": "true"},
        )
        assert second.status_code == 429
        assert "Retry-After" in second.headers
        second_html = second.content.decode("utf-8")
        _assert_csp_safe(second_html)
        assert "data-rate-limit-banner" in second_html


# ---------------------------------------------------------------------------
# Background job polling (GET /jobs/<token>/status/)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_job_status_view_handles_pending_succeeded_timeout_failed_and_404(client: Client) -> None:
    """Verify GET /jobs/<token>/status/ renders pending, result, error alerts, and 404."""
    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.solution = grid_to_string(CLASSIC_EASY_SOLUTION)
    puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    puzzle.save()

    pending_job = SolveJob.objects.create(puzzle=puzzle, status=SolveJob.Status.PENDING)
    pending_resp = client.get(f"/jobs/{pending_job.job_token}/status/")
    assert pending_resp.status_code == 200
    pending_html = pending_resp.content.decode("utf-8")
    _assert_csp_safe(pending_html)
    assert "data-job-pending" in pending_html
    assert f'data-job-token="{pending_job.job_token}"' in pending_html

    pending_job.status = SolveJob.Status.SUCCEEDED
    pending_job.save(update_fields=["status"])
    done_resp = client.get(f"/jobs/{pending_job.job_token}/status/")
    assert done_resp.status_code == 200
    done_html = done_resp.content.decode("utf-8")
    _assert_csp_safe(done_html)
    assert "Unique Solution" in done_html
    done_data = _extract_json_script(done_html, "solve-payload-data")
    assert done_data["solution"] == grid_to_string(CLASSIC_EASY_SOLUTION)

    timeout_job = SolveJob.objects.create(
        puzzle=puzzle,
        status=SolveJob.Status.TIMEOUT,
        error_message="Exceeded 10s solver deadline.",
    )
    timeout_resp = client.get(f"/jobs/{timeout_job.job_token}/status/")
    assert timeout_resp.status_code == 200
    timeout_html = timeout_resp.content.decode("utf-8")
    _assert_csp_safe(timeout_html)
    assert "Timeout" in timeout_html
    assert "data-solve-error" in timeout_html
    assert "Exceeded 10s solver deadline." in timeout_html

    failed_job = SolveJob.objects.create(
        puzzle=puzzle,
        status=SolveJob.Status.FAILED,
        error_message="Unexpected worker failure.",
    )
    failed_resp = client.get(f"/jobs/{failed_job.job_token}/status/")
    assert failed_resp.status_code == 200
    failed_html = failed_resp.content.decode("utf-8")
    _assert_csp_safe(failed_html)
    assert "Solve Failed" in failed_html
    assert "Unexpected worker failure." in failed_html

    missing_resp = client.get("/jobs/nonexistent-token-xyz/status/")
    assert missing_resp.status_code == 404


# ---------------------------------------------------------------------------
# Hints & walkthrough (POST /hints/)
# ---------------------------------------------------------------------------


def test_hint_view_next_walkthrough_and_already_solved(client: Client) -> None:
    """Verify POST /hints/ returns 3-level progressive hints, walkthrough traces, and solved msg."""
    next_resp = client.post(
        "/hints/",
        data=json.dumps(_classic_payload(CLASSIC_EASY.to_string(), hint_mode="next")),
        content_type="application/json",
    )
    assert next_resp.status_code == 200
    next_html = next_resp.content.decode("utf-8")
    _assert_csp_safe(next_html)
    assert 'data-hint-level="1"' in next_html
    assert 'data-hint-level="2"' in next_html
    assert 'data-hint-level="3"' in next_html
    step_data = _extract_json_script(next_html, "hint-step-data")
    assert isinstance(step_data["technique"], str)
    assert isinstance(step_data["explanation"], str)

    walk_resp = client.post(
        "/hints/",
        data=json.dumps(_classic_payload(CLASSIC_EASY.to_string(), hint_mode="walkthrough")),
        content_type="application/json",
    )
    assert walk_resp.status_code == 200
    walk_html = walk_resp.content.decode("utf-8")
    _assert_csp_safe(walk_html)
    assert "data-walkthrough-panel" in walk_html
    walk_steps = _extract_json_script(walk_html, "walkthrough-steps-data")
    assert isinstance(walk_steps, list)
    assert len(walk_steps) > 0

    solved_grid = grid_to_string(CLASSIC_EASY_SOLUTION)
    solved_resp = client.post(
        "/hints/",
        data=json.dumps(_classic_payload(solved_grid, hint_mode="next")),
        content_type="application/json",
    )
    assert solved_resp.status_code == 200
    solved_html = solved_resp.content.decode("utf-8")
    _assert_csp_safe(solved_html)
    assert "data-hint-already-solved" in solved_html

    bad_mode_resp = client.post(
        "/hints/",
        data=json.dumps(_classic_payload(CLASSIC_EASY.to_string(), hint_mode="unknown")),
        content_type="application/json",
    )
    assert bad_mode_resp.status_code == 400


# ---------------------------------------------------------------------------
# Killer Cage Combination Calculator (GET /tools/killer-combinations/)
# ---------------------------------------------------------------------------


def test_killer_combinations_view_full_partial_filtering_and_validation(client: Client) -> None:
    """Verify GET /tools/killer-combinations/ full page, partial fragment, filters, and errors."""
    full_resp = client.get("/tools/killer-combinations/")
    assert full_resp.status_code == 200
    full_html = full_resp.content.decode("utf-8")
    _assert_csp_safe(full_html)
    assert "<!DOCTYPE html>" in full_html
    assert "data-combination-calculator" in full_html
    assert "1 + 2" in full_html

    partial_resp = client.get(
        "/tools/killer-combinations/?size=3&sum=15&include=9&exclude=1",
        headers={"X-Partial-Request": "true"},
    )
    assert partial_resp.status_code == 200
    partial_html = partial_resp.content.decode("utf-8")
    _assert_csp_safe(partial_html)
    assert "<!DOCTYPE html>" not in partial_html
    assert "data-combination-list" in partial_html
    assert "2 + 4 + 9" in partial_html
    assert "1 + 5 + 9" not in partial_html

    invalid_size_resp = client.get(
        "/tools/killer-combinations/?size=99&sum=15",
        headers={"X-Partial-Request": "true"},
    )
    assert invalid_size_resp.status_code == 200
    invalid_html = invalid_size_resp.content.decode("utf-8")
    _assert_csp_safe(invalid_html)
    assert "data-combo-error" in invalid_html

    invalid_digit_resp = client.get(
        "/tools/killer-combinations/?size=2&sum=10&include=abc",
        headers={"X-Partial-Request": "true"},
    )
    assert invalid_digit_resp.status_code == 200
    assert "data-combo-error" in invalid_digit_resp.content.decode("utf-8")
