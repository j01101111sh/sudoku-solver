"""Django 6.0 native background tasks and transaction-safe enqueue helpers."""

from __future__ import annotations

import logging
import secrets
import time
from typing import Any, Protocol

from django.db import transaction
from django.tasks import task

logger = logging.getLogger(__name__)


class EnqueueableTask(Protocol):
    """Structural protocol for Django 6.0 ``Task`` objects."""

    def enqueue(self, *args: Any, **kwargs: Any) -> Any:
        """Enqueue a task with JSON-serializable arguments."""
        ...


def generate_token(nbytes: int = 16) -> str:
    """Generate a cryptographically secure URL-safe random token.

    Args:
        nbytes: Number of random entropy bytes to encode. Must be positive.

    Returns:
        A URL-safe base64 token string generated via ``secrets.token_urlsafe``.

    Raises:
        ValueError: If ``nbytes`` is less than 1.
    """
    if nbytes < 1:
        msg = "nbytes must be a positive integer."
        raise ValueError(msg)
    return secrets.token_urlsafe(nbytes)


@task(queue_name="default")
def ping_worker(correlation_id: str) -> dict[str, str]:
    """Run a diagnostic background task verifying worker execution and logging.

    Args:
        correlation_id: Caller-supplied identifier used to correlate enqueue and
            execution logs across web and worker processes.

    Returns:
        A JSON-serializable payload confirming worker execution metadata.
    """
    started = time.perf_counter()
    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
    logger.info(
        "Executed ping_worker diagnostic task",
        extra={
            "event": "task_ping_worker",
            "correlation_id": correlation_id,
            "queue_name": "default",
            "duration_ms": duration_ms,
        },
    )
    return {
        "status": "pong",
        "correlation_id": correlation_id,
        "queue": "default",
    }


def enqueue_on_commit(
    task_obj: EnqueueableTask,
    *args: Any,
    using: str | None = None,
    **kwargs: Any,
) -> None:
    """Schedule a Django 6.0 task to be enqueued only after database commit.

    Registering ``task_obj.enqueue`` via ``transaction.on_commit`` guarantees
    external workers never read uncommitted database rows if the surrounding
    atomic block is still open or rolls back.

    Args:
        task_obj: Django 6.0 ``Task`` instance (including ``task.using(...)``).
        *args: Positional JSON-serializable arguments forwarded to ``enqueue``.
        using: Optional database connection alias for ``transaction.on_commit``.
        **kwargs: Keyword JSON-serializable arguments forwarded to ``enqueue``.
    """

    def _enqueue_after_commit() -> None:
        task_obj.enqueue(*args, **kwargs)

    transaction.on_commit(_enqueue_after_commit, using=using)
