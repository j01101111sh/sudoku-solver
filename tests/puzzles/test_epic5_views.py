"""Integration tests for Epic 5 views: Play Mode, Import/Export, Share, Print, and Daily Hub."""

from __future__ import annotations

import datetime
import json
import re
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.tasks import task_backends
from django.tasks.backends.dummy import DummyBackend
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from puzzles.models import DailyChallenge, Puzzle, SavedPuzzle, SolveAttempt
from puzzles.services.solver_service import grid_to_string
from sudoku_engine.io import MAX_IMPORT_TEXT_BYTES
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
_JSON_SCRIPT_RE_TEMPLATE = (
    r'<script\b[^>]*id="{script_id}"[^>]*type="application/json"[^>]*>(.*?)</script>'
)

_DUMMY_TASKS_SETTING = {
    "default": {
        "BACKEND": "django.tasks.backends.dummy.DummyBackend",
        "QUEUES": ["default", "solver", "generator"],
    },
}


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after each test."""
    cache.clear()
    yield
    cache.clear()


def _assert_csp_safe(html: str) -> None:
    """Assert that rendered HTML contains zero executable inline scripts, styles, or handlers.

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
        script_id: Value of the ``id`` attribute on the JSON script element.

    Returns:
        Decoded Python object parsed from the embedded JSON script tag.
    """
    pattern = re.compile(
        _JSON_SCRIPT_RE_TEMPLATE.format(script_id=re.escape(script_id)),
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(html)
    assert match is not None, f"Expected <script id='{script_id}' type='application/json'> in HTML."
    return json.loads(match.group(1))


@pytest.mark.django_db
def test_play_workspace_renders_play_mode_and_csp_safe(client: Client) -> None:
    """GET /play/ renders workspace in Play Mode with embedded initial puzzle and strict CSP."""
    response = client.get(reverse("puzzles:play"))
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)
    assert 'data-initial-mode="play"' in html
    initial_data = _extract_json_script(html, "initial-puzzle-data")
    assert initial_data["variant"] in {"classic", "killer"}
    assert len(initial_data["grid"]) == 81


@pytest.mark.django_db(transaction=True)
def test_new_play_puzzle_pulls_from_pool_and_triggers_replenish(client: Client) -> None:
    """POST /play/new/ returns a ready pool puzzle and enqueues replenishment when pool is low."""
    pool_puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY, is_pool_puzzle=True)
    pool_puzzle.solution = grid_to_string(CLASSIC_EASY_SOLUTION)
    pool_puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    pool_puzzle.difficulty_tier = Puzzle.DifficultyTier.EASY
    pool_puzzle.save()

    with override_settings(TASKS=_DUMMY_TASKS_SETTING):
        backend = task_backends["default"]
        assert isinstance(backend, DummyBackend)
        backend.clear()

        response = client.post(
            reverse("puzzles:new_play_puzzle"),
            data=json.dumps({"variant": "classic", "difficulty": "easy"}),
            content_type="application/json",
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["slug"] == pool_puzzle.slug
        assert payload["variant"] == "classic"
        assert payload["difficulty"] == "easy"
        assert payload["grid"] == pool_puzzle.givens
        assert payload["solution"] == pool_puzzle.solution
        assert payload["share_url"] == reverse(
            "puzzles:puzzle_detail", kwargs={"slug": pool_puzzle.slug}
        )
        assert payload["print_url"] == reverse(
            "puzzles:puzzle_print", kwargs={"slug": pool_puzzle.slug}
        )
        assert len(backend.results) == 1
        assert backend.results[0].task.queue_name == "generator"
        backend.clear()

    bad_variant = client.post(
        reverse("puzzles:new_play_puzzle"),
        data=json.dumps({"variant": "hyper", "difficulty": "easy"}),
        content_type="application/json",
    )
    assert bad_variant.status_code == 400


@pytest.mark.django_db
def test_import_and_export_round_trip_and_error_guards(client: Client) -> None:
    """POST /import/ and /export/ round-trip Classic/Killer puzzles and reject bad/oversized."""
    classic_str = CLASSIC_EASY.to_string()
    import_classic = client.post(
        reverse("puzzles:import_puzzle"),
        data=json.dumps({"raw": classic_str}),
        content_type="application/json",
    )
    assert import_classic.status_code == 200
    classic_data = import_classic.json()
    assert classic_data["variant"] == "classic"
    assert classic_data["grid"] == classic_str
    assert classic_data["canonical_hash"] == CLASSIC_EASY.canonical_hash()

    export_classic = client.post(
        reverse("puzzles:export_puzzle"),
        data=json.dumps(
            {
                "variant": "classic",
                "grid": classic_str,
                "cages": [],
                "format": "string",
            }
        ),
        content_type="application/json",
    )
    assert export_classic.status_code == 200
    assert export_classic.json() == {"format": "string", "content": classic_str}

    # Killer canonical JSON round-trip.
    killer_payload = {
        "variant": "killer",
        "grid": KILLER_EASY_ZERO_GIVENS.to_string(),
        "cages": [cage.to_dict() for cage in KILLER_EASY_ZERO_GIVENS.cages],
        "require_full_cage_coverage": True,
    }
    export_killer = client.post(
        reverse("puzzles:export_puzzle"),
        data=json.dumps({**killer_payload, "format": "json"}),
        content_type="application/json",
    )
    assert export_killer.status_code == 200
    exported_json_text = export_killer.json()["content"]

    reimport_killer = client.post(
        reverse("puzzles:import_puzzle"),
        data=json.dumps({"raw": exported_json_text}),
        content_type="application/json",
    )
    assert reimport_killer.status_code == 200
    assert reimport_killer.json()["variant"] == "killer"
    assert reimport_killer.json()["canonical_hash"] == KILLER_EASY_ZERO_GIVENS.canonical_hash()

    # Malformed input -> 400 JSON and CSP-safe partial banner.
    bad_json = client.post(
        reverse("puzzles:import_puzzle"),
        data=json.dumps({"raw": "not-a-valid-sudoku!!!"}),
        content_type="application/json",
    )
    assert bad_json.status_code == 400
    assert bad_json.json()["error"] == "invalid_import"
    assert len(bad_json.json()["details"]) >= 1

    bad_partial = client.post(
        reverse("puzzles:import_puzzle"),
        data=json.dumps({"raw": "123"}),
        content_type="application/json",
        HTTP_X_PARTIAL_REQUEST="true",
    )
    assert bad_partial.status_code == 400
    _assert_csp_safe(bad_partial.content.decode("utf-8"))
    assert b"data-puzzle-error-banner" in bad_partial.content

    # Oversized payload (> 64 KiB) -> 413.
    oversized = client.post(
        reverse("puzzles:import_puzzle"),
        data="0" * (MAX_IMPORT_TEXT_BYTES + 128),
        content_type="text/plain",
    )
    assert oversized.status_code == 413


@pytest.mark.django_db
def test_share_deduplication_permalink_opengraph_and_print_views(client: Client) -> None:
    """POST /share/ deduplicates puzzles; /p/<slug>/ and /p/<slug>/print/ render safely."""
    payload = {"variant": "classic", "grid": CLASSIC_EASY.to_string(), "cages": []}

    first = client.post(
        reverse("puzzles:share_puzzle"),
        data=json.dumps(payload),
        content_type="application/json",
    )
    second = client.post(
        reverse("puzzles:share_puzzle"),
        data=json.dumps(payload),
        content_type="application/json",
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["slug"] == second.json()["slug"]
    assert Puzzle.objects.count() == 1

    slug = first.json()["slug"]
    detail_url = first.json()["share_url"]
    print_url = first.json()["print_url"]

    # Permalink defaults to Play Mode and includes OpenGraph metadata.
    detail_resp = client.get(detail_url)
    assert detail_resp.status_code == 200
    detail_html = detail_resp.content.decode("utf-8")
    _assert_csp_safe(detail_html)
    assert 'data-initial-mode="play"' in detail_html
    assert 'property="og:title"' in detail_html
    assert 'property="og:description"' in detail_html

    # Permalink with ?mode=solver switches to Solver Mode.
    solver_resp = client.get(f"{detail_url}?mode=solver")
    assert solver_resp.status_code == 200
    assert 'data-initial-mode="solver"' in solver_resp.content.decode("utf-8")

    # Unknown slug -> 404.
    assert (
        client.get(reverse("puzzles:puzzle_detail", kwargs={"slug": "does-not-exist"})).status_code
        == 404
    )
    assert (
        client.get(reverse("puzzles:puzzle_print", kwargs={"slug": "does-not-exist"})).status_code
        == 404
    )

    # Print view without ?solution=1 omits solution page; with ?solution=1 includes it.
    print_only = client.get(print_url)
    assert print_only.status_code == 200
    print_only_html = print_only.content.decode("utf-8")
    _assert_csp_safe(print_only_html)
    assert "data-print-puzzle-grid" in print_only_html
    assert "data-print-solution-section" not in print_only_html

    print_with_sol = client.get(f"{print_url}?solution=1")
    assert print_with_sol.status_code == 200
    print_sol_html = print_with_sol.content.decode("utf-8")
    _assert_csp_safe(print_sol_html)
    assert "data-print-solution-section" in print_sol_html
    assert "data-print-solution-grid" in print_sol_html

    # Authenticated user is_saved flag reflected on detail view.
    user_model = get_user_model()
    secret_val = f"Pass-{secrets.token_urlsafe(10)}!1"
    user = user_model.objects.create_user(username="saver_user", password=secret_val)
    puzzle = Puzzle.objects.get(slug=slug)
    SavedPuzzle.objects.create(user=user, puzzle=puzzle)
    client.login(username="saver_user", password=secret_val)
    authed_detail = client.get(detail_url)
    assert authed_detail.context["is_saved"] is True


@pytest.mark.django_db
def test_daily_hub_future_gating_play_and_verified_submission(client: Client) -> None:
    """Daily hub gates future dates, daily play embeds ID, and submit verifies & tracks streaks."""
    today = timezone.now().date()
    yesterday = today - datetime.timedelta(days=1)
    tomorrow = today + datetime.timedelta(days=1)

    classic_puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    classic_puzzle.solution = grid_to_string(CLASSIC_EASY_SOLUTION)
    classic_puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    classic_puzzle.difficulty_tier = Puzzle.DifficultyTier.EASY
    classic_puzzle.save()

    killer_puzzle = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS)
    killer_puzzle.solution = grid_to_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)
    killer_puzzle.solution_status = Puzzle.SolutionStatus.SOLVED_UNIQUE
    killer_puzzle.difficulty_tier = Puzzle.DifficultyTier.EASY
    killer_puzzle.save()

    dc_yesterday = DailyChallenge.objects.create(
        challenge_date=yesterday,
        variant=Puzzle.Variant.KILLER,
        puzzle=killer_puzzle,
    )
    dc_today = DailyChallenge.objects.create(
        challenge_date=today,
        variant=Puzzle.Variant.CLASSIC,
        puzzle=classic_puzzle,
    )
    dc_tomorrow = DailyChallenge.objects.create(
        challenge_date=tomorrow,
        variant=Puzzle.Variant.CLASSIC,
        puzzle=classic_puzzle,
    )

    # Hub renders today + archive, NEVER exposes tomorrow.
    hub_resp = client.get(reverse("puzzles:daily_hub"))
    assert hub_resp.status_code == 200
    hub_html = hub_resp.content.decode("utf-8")
    _assert_csp_safe(hub_html)
    assert today.isoformat() in hub_html
    assert yesterday.isoformat() in hub_html
    assert tomorrow.isoformat() not in hub_html

    # Partial hub request returns #daily_archive only.
    archive_partial = client.get(
        reverse("puzzles:daily_hub"),
        HTTP_X_PARTIAL_REQUEST="true",
    )
    assert archive_partial.status_code == 200
    assert b"data-daily-archive" in archive_partial.content
    assert b"<!DOCTYPE html>" not in archive_partial.content

    # Strict future-date gate on daily play route -> 404.
    future_play = client.get(
        reverse(
            "puzzles:daily_play",
            kwargs={"challenge_date": tomorrow.isoformat(), "variant": "classic"},
        )
    )
    assert future_play.status_code == 404

    # Invalid date -> 404.
    bad_date = client.get(
        reverse(
            "puzzles:daily_play",
            kwargs={"challenge_date": "not-a-date", "variant": "classic"},
        )
    )
    assert bad_date.status_code == 404

    # Today's daily play route loads Play Mode with daily_challenge_id.
    today_play = client.get(
        reverse(
            "puzzles:daily_play",
            kwargs={"challenge_date": today.isoformat(), "variant": "classic"},
        )
    )
    assert today_play.status_code == 200
    today_play_html = today_play.content.decode("utf-8")
    _assert_csp_safe(today_play_html)
    initial_data = _extract_json_script(today_play_html, "initial-puzzle-data")
    assert initial_data["daily_challenge_id"] == dc_today.pk

    # Submitting a future challenge returns 404.
    future_submit = client.post(
        reverse("puzzles:daily_submit"),
        data=json.dumps(
            {
                "daily_challenge_id": dc_tomorrow.pk,
                "grid": classic_puzzle.solution,
                "elapsed_seconds": 60,
            }
        ),
        content_type="application/json",
    )
    assert future_submit.status_code == 404

    # Submitting an invalid grid returns 400.
    invalid_submit = client.post(
        reverse("puzzles:daily_submit"),
        data=json.dumps(
            {
                "daily_challenge_id": dc_today.pk,
                "grid": "1" * 81,
                "elapsed_seconds": 45,
            }
        ),
        content_type="application/json",
    )
    assert invalid_submit.status_code == 400

    # Submitting yesterday's + today's valid solutions increments streak from 1 to 2.
    submit_yesterday = client.post(
        reverse("puzzles:daily_submit"),
        data=json.dumps(
            {
                "daily_challenge_id": dc_yesterday.pk,
                "grid": killer_puzzle.solution,
                "elapsed_seconds": 210,
                "hints_used": 1,
                "mistakes_count": 0,
            }
        ),
        content_type="application/json",
    )
    assert submit_yesterday.status_code == 200
    y_data = submit_yesterday.json()
    assert y_data["verified"] is True
    assert y_data["current_streak"] == 1
    assert y_data["longest_streak"] == 1

    submit_today = client.post(
        reverse("puzzles:daily_submit"),
        data=json.dumps(
            {
                "daily_challenge_id": dc_today.pk,
                "grid": classic_puzzle.solution,
                "elapsed_seconds": 95,
                "hints_used": 0,
                "mistakes_count": 1,
            }
        ),
        content_type="application/json",
    )
    assert submit_today.status_code == 200
    t_data = submit_today.json()
    assert t_data["verified"] is True
    assert t_data["current_streak"] == 2
    assert t_data["longest_streak"] == 2
    assert SolveAttempt.objects.filter(daily_challenge=dc_today).exists()
