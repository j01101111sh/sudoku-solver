"""Views for the puzzles application, demonstrating Django 6.0 Template Partials."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from puzzles.tasks import generate_token

logger = logging.getLogger(__name__)

_PLATFORM_FEATURES: tuple[str, ...] = (
    "Python 3.14 & Django 6.0",
    "Native CSP Middleware & Nonces",
    "Django 6.0 Template Partials",
    "Django 6.0 Background Tasks",
    "TypeScript 7.0 & Tailwind CSS v4",
)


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

    is_partial = request.headers.get("X-Partial-Request", "").strip().lower() == "true"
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
