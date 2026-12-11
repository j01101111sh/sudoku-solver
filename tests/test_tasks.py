"""Unit tests for Django 6.0 background tasks, backends, queues, and on_commit."""

from __future__ import annotations

import logging

import pytest
from django.db import transaction
from django.tasks import TaskResultStatus, task_backends
from django.tasks.backends.dummy import DummyBackend
from django.tasks.exceptions import InvalidTask
from django.test import override_settings

from puzzles.tasks import enqueue_on_commit, generate_token, ping_worker

_DUMMY_TASKS_SETTING = {
    "default": {
        "BACKEND": "django.tasks.backends.dummy.DummyBackend",
        "QUEUES": ["default", "solver", "generator"],
    },
}


def test_ping_worker_executes_with_immediate_backend(caplog: pytest.LogCaptureFixture) -> None:
    """Verify ping_worker executes immediately under ImmediateBackend and logs metrics."""
    with caplog.at_level(logging.INFO, logger="puzzles.tasks"):
        result = ping_worker.enqueue(correlation_id="corr-immediate-1")

    assert result.status == TaskResultStatus.SUCCESSFUL
    assert result.return_value == {
        "status": "pong",
        "correlation_id": "corr-immediate-1",
        "queue": "default",
    }
    assert any("Executed ping_worker diagnostic task" in rec.message for rec in caplog.records)


@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_ping_worker_records_in_dummy_backend() -> None:
    """Verify DummyBackend captures enqueued tasks without executing them."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    result = ping_worker.enqueue(correlation_id="corr-dummy-1")
    assert result.status == TaskResultStatus.READY
    assert len(backend.results) == 1
    assert backend.results[0].id == result.id

    backend.clear()
    assert backend.results == []


@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_named_queues_and_invalid_queue_validation() -> None:
    """Verify allowed named queues succeed and unknown queues raise InvalidTask."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    solver_result = ping_worker.using(queue_name="solver").enqueue("corr-solver")
    generator_result = ping_worker.using(queue_name="generator").enqueue("corr-generator")
    assert solver_result.task.queue_name == "solver"
    assert generator_result.task.queue_name == "generator"
    assert len(backend.results) == 2

    with pytest.raises(InvalidTask):
        ping_worker.using(queue_name="nonexistent").enqueue("corr-invalid")

    backend.clear()


@pytest.mark.django_db(transaction=True)
@override_settings(TASKS=_DUMMY_TASKS_SETTING)
def test_enqueue_on_commit_respects_transaction_boundaries() -> None:
    """Verify enqueue_on_commit dispatches only when the surrounding DB transaction commits."""
    backend = task_backends["default"]
    assert isinstance(backend, DummyBackend)
    backend.clear()

    with transaction.atomic():
        enqueue_on_commit(ping_worker, correlation_id="corr-committed")
        assert len(backend.results) == 0

    assert len(backend.results) == 1
    assert backend.results[0].kwargs == {"correlation_id": "corr-committed"}

    backend.clear()

    with pytest.raises(RuntimeError, match="force rollback"), transaction.atomic():
        enqueue_on_commit(ping_worker, correlation_id="corr-rolled-back")
        msg = "force rollback"
        raise RuntimeError(msg)

    assert backend.results == []


def test_generate_token_returns_unique_tokens_and_validates_length() -> None:
    """Verify generate_token uses cryptographic entropy and rejects non-positive sizes."""
    first = generate_token(16)
    second = generate_token(16)
    assert first != second
    assert len(first) >= 16

    with pytest.raises(ValueError, match="positive integer"):
        generate_token(0)
