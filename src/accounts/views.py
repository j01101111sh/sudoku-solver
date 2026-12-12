"""Views for optional user accounts, saved puzzle library, and personal statistics."""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable
from typing import Any

from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import LoginView, LogoutView
from django.db.models import Avg, Count, Min, Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.forms import (
    AccountLoginForm,
    AccountPasswordResetRequestForm,
    AccountRegistrationForm,
)
from accounts.models import User
from puzzles.models import Puzzle, SavedPuzzle, SolveAttempt
from puzzles.tasks import enqueue_on_commit, send_account_email_task

__all__ = [
    "AccountLoginView",
    "AccountLogoutView",
    "compute_daily_streaks",
    "dashboard_view",
    "delete_saved_puzzle_view",
    "password_reset_done_view",
    "password_reset_view",
    "register_view",
    "toggle_saved_puzzle_view",
]

logger = logging.getLogger(__name__)

_VARIANT_LABELS: dict[str, str] = {str(k): str(v) for k, v in Puzzle.Variant.choices}
_DIFFICULTY_LABELS: dict[str, str] = {str(k): str(v) for k, v in Puzzle.DifficultyTier.choices}


def _is_partial_request(request: HttpRequest) -> bool:
    """Return whether ``request`` expects a Django Template Partial fragment.

    Args:
        request: Incoming Django HTTP request.

    Returns:
        ``True`` when the ``X-Partial-Request`` header equals ``"true"``
        (case-insensitive).
    """
    return request.headers.get("X-Partial-Request", "").strip().lower() == "true"


def compute_daily_streaks(
    dates: Iterable[datetime.date],
    *,
    today: datetime.date | None = None,
) -> tuple[int, int]:
    """Compute current and longest UTC daily challenge completion streaks.

    Duplicate dates are collapsed so completing both Classic and Killer daily
    challenges on the same UTC date counts once toward the streak. A current
    streak remains active if the user completed a challenge on ``today`` or on
    ``today - 1 day``.

    Args:
        dates: Iterable of UTC ``datetime.date`` objects for completed daily
            challenges.
        today: Optional reference UTC date. Defaults to ``timezone.now().date()``.

    Returns:
        A ``(current_streak, longest_streak)`` tuple of non-negative integers.
    """
    unique_dates = sorted(set(dates))
    if not unique_dates:
        return (0, 0)

    longest = 1
    running = 1
    one_day = datetime.timedelta(days=1)
    for prev_day, curr_day in zip(unique_dates, unique_dates[1:], strict=False):
        if curr_day - prev_day == one_day:
            running += 1
            if running > longest:
                longest = running
        else:
            running = 1

    ref_today = today if today is not None else timezone.now().date()
    date_set = set(unique_dates)

    if ref_today in date_set:
        cursor = ref_today
    elif (ref_today - one_day) in date_set:
        cursor = ref_today - one_day
    else:
        return (0, longest)

    current = 0
    while cursor in date_set:
        current += 1
        cursor -= one_day

    return (current, longest)


def _build_dashboard_context(user: Any) -> dict[str, Any]:
    """Assemble saved library, created puzzles, and solve statistics for ``user``.

    Args:
        user: Authenticated :class:`accounts.models.User` instance.

    Returns:
        Template context dictionary for ``accounts/dashboard.html`` and its
        inline template partials.
    """
    saved_puzzles = list(
        SavedPuzzle.objects.filter(user=user).select_related("puzzle").order_by("-created_at")
    )
    created_puzzles = list(Puzzle.objects.filter(created_by=user).order_by("-created_at")[:50])

    attempts_qs = SolveAttempt.objects.filter(user=user)
    aggregates = attempts_qs.aggregate(
        total_attempts=Count("id"),
        total_hints=Sum("hints_used"),
        total_mistakes=Sum("mistakes_count"),
        avg_elapsed_seconds=Avg("elapsed_seconds"),
    )

    grouped_rows = (
        attempts_qs.values("puzzle__variant", "puzzle__difficulty_tier")
        .annotate(
            attempt_count=Count("id"),
            avg_elapsed_seconds=Avg("elapsed_seconds"),
            best_elapsed_seconds=Min("elapsed_seconds"),
        )
        .order_by("puzzle__variant", "puzzle__difficulty_tier")
    )

    stats_by_group: list[dict[str, object]] = []
    for row in grouped_rows:
        variant_key = str(row["puzzle__variant"] or "")
        tier_key = str(row["puzzle__difficulty_tier"] or "")
        avg_val = row["avg_elapsed_seconds"]
        stats_by_group.append(
            {
                "variant": variant_key,
                "variant_label": _VARIANT_LABELS.get(variant_key, variant_key.title()),
                "difficulty_tier": tier_key,
                "difficulty_label": _DIFFICULTY_LABELS.get(tier_key, "Ungraded"),
                "attempt_count": int(row["attempt_count"] or 0),
                "avg_elapsed_seconds": round(float(avg_val), 1) if avg_val is not None else 0.0,
                "best_elapsed_seconds": int(row["best_elapsed_seconds"] or 0),
            }
        )

    daily_dates = list(
        attempts_qs.filter(daily_challenge__isnull=False).values_list(
            "daily_challenge__challenge_date",
            flat=True,
        )
    )
    current_streak, longest_streak = compute_daily_streaks(daily_dates)

    overall_avg = aggregates["avg_elapsed_seconds"]
    return {
        "saved_puzzles": saved_puzzles,
        "created_puzzles": created_puzzles,
        "stats_by_group": stats_by_group,
        "total_attempts": int(aggregates["total_attempts"] or 0),
        "total_hints": int(aggregates["total_hints"] or 0),
        "total_mistakes": int(aggregates["total_mistakes"] or 0),
        "overall_avg_seconds": round(float(overall_avg), 1) if overall_avg is not None else 0.0,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "daily_completed_count": len(set(daily_dates)),
    }


@login_required(login_url="accounts:login")
@require_GET
def dashboard_view(request: HttpRequest) -> HttpResponse:
    """Render the authenticated user's account dashboard or requested template partial.

    Args:
        request: Incoming authenticated GET request.

    Returns:
        Full dashboard HTML response, or the ``#saved_library`` / ``#stats_panel``
        template partial when ``X-Partial-Request: true`` is present.
    """
    context = _build_dashboard_context(request.user)
    if _is_partial_request(request):
        partial_name = request.GET.get("partial", "saved_library").strip().lower()
        if partial_name == "stats_panel":
            return render(request, "accounts/dashboard.html#stats_panel", context)
        return render(request, "accounts/dashboard.html#saved_library", context)
    return render(request, "accounts/dashboard.html", context)


@require_http_methods(["GET", "POST"])
def register_view(request: HttpRequest) -> HttpResponse:
    """Handle optional user account registration and immediate login.

    Args:
        request: Incoming GET or POST HTTP request.

    Returns:
        Redirect to ``accounts:dashboard`` on successful signup, or the
        registration form page on GET or validation error.
    """
    if request.user.is_authenticated:
        return redirect("accounts:dashboard")

    if request.method == "POST":
        form = AccountRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            auth_login(request, user)
            logger.info(
                "Registered new user account id=%s",
                user.pk,
                extra={
                    "event": "account_registered",
                    "user_id": user.pk,
                },
            )
            return redirect("accounts:dashboard")
    else:
        form = AccountRegistrationForm()

    return render(request, "accounts/register.html", {"form": form})


class AccountLoginView(LoginView):
    """Session login view redirecting authenticated users to their dashboard."""

    template_name = "accounts/login.html"
    authentication_form = AccountLoginForm
    redirect_authenticated_user = True
    next_page = reverse_lazy("accounts:dashboard")


class AccountLogoutView(LogoutView):
    """POST-only session logout view redirecting back to the solver workspace."""

    http_method_names = ["post", "options"]
    next_page = reverse_lazy("puzzles:workspace")


@require_http_methods(["GET", "POST"])
def password_reset_view(request: HttpRequest) -> HttpResponse:
    """Dispatch an asynchronous password reset email without leaking account existence.

    Args:
        request: Incoming GET or POST HTTP request.

    Returns:
        Redirect to ``accounts:password_reset_done`` on valid form submission,
        or the password reset request template on GET or invalid input.
    """
    if request.method == "POST":
        form = AccountPasswordResetRequestForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"]
            matching_users = User.objects.filter(email__iexact=email, is_active=True)
            for user in matching_users:
                if not user.has_usable_password():
                    continue
                uid = urlsafe_base64_encode(force_bytes(user.pk))
                token = default_token_generator.make_token(user)
                reset_path = f"{reverse('accounts:password_reset')}?uid={uid}&token={token}"
                reset_url = request.build_absolute_uri(reset_path)
                subject = "Reset your Sudoku Solver password"
                body = (
                    "You requested a password reset for your Sudoku Solver account.\n\n"
                    f"Use the following link to continue: {reset_url}\n\n"
                    "If you did not request this reset, you can safely ignore this email."
                )
                enqueue_on_commit(
                    send_account_email_task,
                    subject=subject,
                    body=body,
                    recipient_email=user.email,
                )
            return redirect("accounts:password_reset_done")
    else:
        form = AccountPasswordResetRequestForm()

    return render(request, "accounts/password_reset.html", {"form": form})


@require_GET
def password_reset_done_view(request: HttpRequest) -> HttpResponse:
    """Render the generic password reset confirmation page.

    Args:
        request: Incoming GET HTTP request.

    Returns:
        Rendered ``accounts/password_reset_done.html`` confirmation response.
    """
    return render(request, "accounts/password_reset_done.html")


@login_required(login_url="accounts:login")
@require_POST
def toggle_saved_puzzle_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Toggle a puzzle bookmark in the authenticated user's saved library.

    Args:
        request: Incoming authenticated POST request.
        slug: Unique URL slug of the :class:`puzzles.models.Puzzle` to toggle.

    Returns:
        Rendered ``accounts/dashboard.html#saved_library`` partial when
        ``X-Partial-Request: true`` is set, otherwise a JSON response
        containing ``{"saved": bool, "slug": str}``.
    """
    puzzle = get_object_or_404(Puzzle, slug=slug)
    existing = SavedPuzzle.objects.filter(user=request.user, puzzle=puzzle).first()
    if existing is not None:
        existing.delete()
        saved = False
    else:
        title = request.POST.get("title", "").strip()[:120]
        SavedPuzzle.objects.create(user=request.user, puzzle=puzzle, title=title)
        saved = True

    if _is_partial_request(request):
        context = _build_dashboard_context(request.user)
        return render(request, "accounts/dashboard.html#saved_library", context)

    return JsonResponse({"saved": saved, "slug": puzzle.slug})


@login_required(login_url="accounts:login")
@require_POST
def delete_saved_puzzle_view(request: HttpRequest, saved_id: int) -> HttpResponse:
    """Delete a saved puzzle entry strictly owned by the authenticated user.

    Returns HTTP 404 when ``saved_id`` does not exist or belongs to another
    user so cross-user resource enumeration is prevented.

    Args:
        request: Incoming authenticated POST request.
        saved_id: Primary key of the :class:`puzzles.models.SavedPuzzle` row.

    Returns:
        Rendered ``accounts/dashboard.html#saved_library`` partial for partial
        requests, or a redirect to ``accounts:dashboard`` otherwise.
    """
    saved_entry = get_object_or_404(SavedPuzzle, pk=saved_id, user=request.user)
    saved_entry.delete()

    if _is_partial_request(request):
        context = _build_dashboard_context(request.user)
        return render(request, "accounts/dashboard.html#saved_library", context)

    return redirect("accounts:dashboard")
