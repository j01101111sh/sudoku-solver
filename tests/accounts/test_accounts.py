"""Tests for optional user accounts, saved puzzle library, stats, and streaks."""

from __future__ import annotations

import datetime
import secrets
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.views import compute_daily_streaks
from puzzles.models import DailyChallenge, Puzzle, SavedPuzzle, SolveAttempt
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_MEDIUM,
    KILLER_EASY_ZERO_GIVENS,
)


def _new_test_secret() -> str:
    """Generate a strong random credential string for test user accounts."""
    return f"TestPass-{secrets.token_urlsafe(12)}!9"


def _create_user(
    username: str,
    *,
    email: str = "",
    credential: str | None = None,
) -> tuple[Any, str]:
    """Create and persist a user via ``AUTH_USER_MODEL`` and return ``(user, credential)``."""
    user_model = get_user_model()
    secret_val = credential or _new_test_secret()
    user = user_model.objects.create_user(
        username=username,
        email=email,
        password=secret_val,
    )
    return user, secret_val


def test_compute_daily_streaks_handles_empty_consecutive_gaps_and_duplicates() -> None:
    """compute_daily_streaks calculates current and longest streaks accurately across edge cases."""
    today = datetime.date(2026, 12, 11)

    assert compute_daily_streaks([], today=today) == (0, 0)
    assert compute_daily_streaks([today], today=today) == (1, 1)

    # Consecutive days ending today with duplicate entries on the same day.
    consecutive = [
        datetime.date(2026, 12, 9),
        datetime.date(2026, 12, 10),
        datetime.date(2026, 12, 10),
        datetime.date(2026, 12, 11),
    ]
    assert compute_daily_streaks(consecutive, today=today) == (3, 3)

    # Active streak ending yesterday (user has not yet solved today's challenge).
    ending_yesterday = [
        datetime.date(2026, 12, 9),
        datetime.date(2026, 12, 10),
    ]
    assert compute_daily_streaks(ending_yesterday, today=today) == (2, 2)

    # Gap before yesterday resets current streak to 0 while preserving longest streak.
    broken_streak = [
        datetime.date(2026, 12, 1),
        datetime.date(2026, 12, 2),
        datetime.date(2026, 12, 3),
        datetime.date(2026, 12, 4),
    ]
    assert compute_daily_streaks(broken_streak, today=today) == (0, 4)

    # Older longer streak plus newer shorter active streak.
    mixed = [
        datetime.date(2026, 12, 1),
        datetime.date(2026, 12, 2),
        datetime.date(2026, 12, 3),
        datetime.date(2026, 12, 4),
        datetime.date(2026, 12, 10),
        datetime.date(2026, 12, 11),
    ]
    assert compute_daily_streaks(mixed, today=today) == (2, 4)


@pytest.mark.django_db
def test_anonymous_access_to_workspace_and_dashboard_redirect(client: Client) -> None:
    """Anonymous visitors can use solver pages freely while /account/ redirects to login."""
    home_response = client.get(reverse("puzzles:home"))
    assert home_response.status_code == 200

    workspace_response = client.get(reverse("puzzles:workspace"))
    assert workspace_response.status_code == 200

    dashboard_response = client.get(reverse("accounts:dashboard"))
    assert dashboard_response.status_code == 302
    assert reverse("accounts:login") in dashboard_response["Location"]


@pytest.mark.django_db
def test_user_registration_login_and_post_only_logout(client: Client) -> None:
    """Users can register, sign in, and sign out only via POST."""
    secret_val = _new_test_secret()

    get_register = client.get(reverse("accounts:register"))
    assert get_register.status_code == 200

    register_response = client.post(
        reverse("accounts:register"),
        data={
            "username": "alice_solver",
            "email": "Alice@Example.com",
            "password1": secret_val,
            "password2": secret_val,
        },
    )
    assert register_response.status_code == 302
    assert register_response["Location"] == reverse("accounts:dashboard")

    user_model = get_user_model()
    alice = user_model.objects.get(username="alice_solver")
    assert alice.email == "alice@example.com"

    # Authenticated user visiting /account/register/ redirects to dashboard.
    already_authed = client.get(reverse("accounts:register"))
    assert already_authed.status_code == 302
    assert already_authed["Location"] == reverse("accounts:dashboard")

    # GET logout is rejected (POST-only).
    get_logout = client.get(reverse("accounts:logout"))
    assert get_logout.status_code == 405

    # POST logout signs out and redirects to workspace.
    post_logout = client.post(reverse("accounts:logout"))
    assert post_logout.status_code == 302
    assert post_logout["Location"] == reverse("puzzles:workspace")

    # Sign back in via login view.
    login_response = client.post(
        reverse("accounts:login"),
        data={"username": "alice_solver", "password": secret_val},
    )
    assert login_response.status_code == 302
    assert login_response["Location"] == reverse("accounts:dashboard")


@pytest.mark.django_db(transaction=True)
def test_password_reset_dispatches_email_and_prevents_enumeration(
    client: Client,
    mailoutbox: list[Any],
) -> None:
    """Password reset sends email via ImmediateBackend for active users and hides missing emails."""
    _create_user("bob_reset", email="bob@example.com")

    get_response = client.get(reverse("accounts:password_reset"))
    assert get_response.status_code == 200

    # Existing email dispatches reset link email.
    post_existing = client.post(
        reverse("accounts:password_reset"),
        data={"email": "BOB@example.com"},
    )
    assert post_existing.status_code == 302
    assert post_existing["Location"] == reverse("accounts:password_reset_done")
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == ["bob@example.com"]
    assert "uid=" in mailoutbox[0].body
    assert "token=" in mailoutbox[0].body

    # Non-existent email returns identical redirect without sending mail.
    mailoutbox.clear()
    post_unknown = client.post(
        reverse("accounts:password_reset"),
        data={"email": "nobody@example.com"},
    )
    assert post_unknown.status_code == 302
    assert post_unknown["Location"] == reverse("accounts:password_reset_done")
    assert len(mailoutbox) == 0

    done_response = client.get(reverse("accounts:password_reset_done"))
    assert done_response.status_code == 200


@pytest.mark.django_db
def test_saved_puzzle_toggle_and_cross_user_delete_isolation(client: Client) -> None:
    """Saved puzzles toggle cleanly and cannot be deleted by a different user."""
    owner, owner_secret = _create_user("owner_user")
    other, other_secret = _create_user("other_user")

    puzzle = Puzzle.from_domain_puzzle(CLASSIC_EASY)
    puzzle.save()

    client.login(username=owner.username, password=owner_secret)
    toggle_url = reverse("accounts:toggle_saved_puzzle", kwargs={"slug": puzzle.slug})

    # First toggle saves the puzzle and returns JSON.
    save_resp = client.post(toggle_url, data={"title": "Morning Classic"})
    assert save_resp.status_code == 200
    assert save_resp.json() == {"saved": True, "slug": puzzle.slug}
    saved_entry = SavedPuzzle.objects.get(user=owner, puzzle=puzzle)
    assert saved_entry.title == "Morning Classic"

    # Partial toggle removes it and returns HTML partial fragment.
    partial_unsave = client.post(toggle_url, HTTP_X_PARTIAL_REQUEST="true")
    assert partial_unsave.status_code == 200
    assert b"data-saved-library" in partial_unsave.content
    assert b"<!DOCTYPE html>" not in partial_unsave.content
    assert not SavedPuzzle.objects.filter(user=owner, puzzle=puzzle).exists()

    # Re-save so we can test cross-user delete authorization isolation.
    saved_entry = SavedPuzzle.objects.create(user=owner, puzzle=puzzle, title="Private Bookmark")
    delete_url = reverse("accounts:delete_saved_puzzle", kwargs={"saved_id": saved_entry.pk})

    # Another user receives 404 and entry remains intact.
    client.login(username=other.username, password=other_secret)
    forbidden_delete = client.post(delete_url)
    assert forbidden_delete.status_code == 404
    assert SavedPuzzle.objects.filter(pk=saved_entry.pk).exists()

    # Owner can delete via partial request.
    client.login(username=owner.username, password=owner_secret)
    owner_delete = client.post(delete_url, HTTP_X_PARTIAL_REQUEST="true")
    assert owner_delete.status_code == 200
    assert b"data-saved-library" in owner_delete.content
    assert not SavedPuzzle.objects.filter(pk=saved_entry.pk).exists()


@pytest.mark.django_db
def test_dashboard_stats_streaks_and_template_partials(client: Client) -> None:
    """Dashboard computes stats by variant/difficulty, UTC streaks, and renders inline partials."""
    user, secret_val = _create_user("stats_player")
    client.login(username=user.username, password=secret_val)

    classic_easy = Puzzle.from_domain_puzzle(CLASSIC_EASY, created_by=user)
    classic_easy.difficulty_tier = Puzzle.DifficultyTier.EASY
    classic_easy.save()

    classic_medium = Puzzle.from_domain_puzzle(CLASSIC_MEDIUM)
    classic_medium.difficulty_tier = Puzzle.DifficultyTier.MEDIUM
    classic_medium.save()

    killer_easy = Puzzle.from_domain_puzzle(KILLER_EASY_ZERO_GIVENS)
    killer_easy.difficulty_tier = Puzzle.DifficultyTier.EASY
    killer_easy.save()

    SavedPuzzle.objects.create(user=user, puzzle=killer_easy, title="Favorite Killer")

    today = timezone.now().date()
    yesterday = today - datetime.timedelta(days=1)
    dc_today = DailyChallenge.objects.create(
        challenge_date=today,
        variant=Puzzle.Variant.CLASSIC,
        puzzle=classic_easy,
    )
    dc_yesterday = DailyChallenge.objects.create(
        challenge_date=yesterday,
        variant=Puzzle.Variant.KILLER,
        puzzle=killer_easy,
    )

    SolveAttempt.objects.create(
        puzzle=classic_easy,
        user=user,
        daily_challenge=dc_today,
        elapsed_seconds=120,
        hints_used=1,
        mistakes_count=0,
    )
    SolveAttempt.objects.create(
        puzzle=classic_easy,
        user=user,
        elapsed_seconds=180,
        hints_used=0,
        mistakes_count=2,
    )
    SolveAttempt.objects.create(
        puzzle=killer_easy,
        user=user,
        daily_challenge=dc_yesterday,
        elapsed_seconds=300,
        hints_used=2,
        mistakes_count=1,
    )
    SolveAttempt.objects.create(
        puzzle=classic_medium,
        user=user,
        elapsed_seconds=240,
    )

    full_response = client.get(reverse("accounts:dashboard"))
    assert full_response.status_code == 200
    assert full_response.context["current_streak"] == 2
    assert full_response.context["longest_streak"] == 2
    assert full_response.context["total_attempts"] == 4
    assert len(full_response.context["saved_puzzles"]) == 1
    assert len(full_response.context["created_puzzles"]) == 1
    assert len(full_response.context["stats_by_group"]) == 3
    assert b"Favorite Killer" in full_response.content

    saved_partial = client.get(
        reverse("accounts:dashboard"),
        HTTP_X_PARTIAL_REQUEST="true",
    )
    assert saved_partial.status_code == 200
    assert b"data-saved-library" in saved_partial.content
    assert b"<!DOCTYPE html>" not in saved_partial.content

    stats_partial = client.get(
        f"{reverse('accounts:dashboard')}?partial=stats_panel",
        HTTP_X_PARTIAL_REQUEST="true",
    )
    assert stats_partial.status_code == 200
    assert b"data-stats-panel" in stats_partial.content
    assert b"<!DOCTYPE html>" not in stats_partial.content
