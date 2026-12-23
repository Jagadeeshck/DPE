"""The scheduled worker process entry point builds the access service and survives a failing tick."""
from __future__ import annotations
import logging
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from dpe.secrets import SecretResolver
from dpe.tenancy import TenantStatus
from dpe_api.access.service import AccessService
from dpe_store import InMemoryRepository
from dpe_worker import InMemoryJobQueue, ScheduledTasks, Worker
from dpe_worker.models import JobResult
from dpe_worker.scheduled_main import build_scheduled_tasks, run_forever
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "access"))
from access_fakes import Clock, PermissionTrackingClient, WritePolicy, make_provider  # noqa: E402


def test_build_scheduled_tasks_wires_the_access_service_and_ticks() -> None:
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t")
    provider, _ = make_provider(PermissionTrackingClient())
    clock = Clock()
    tasks = build_scheduled_tasks(repo, SecretResolver({}), provider, WritePolicy(), clock=clock)
    assert isinstance(tasks, ScheduledTasks) and isinstance(tasks.access, AccessService)
    assert tasks.access.provider is provider
    result = tasks.tick()
    assert result.tenants[tenant.id].error is None
    repo.platform.tenants.set_status(tenant.id, TenantStatus.suspended)
    assert tasks.tick().tenants[tenant.id].error is None


class _Boom:
    def maybe_tick(self):
        raise RuntimeError("secret-value-123")


def test_run_forever_logs_failed_ticks_and_keeps_going(caplog) -> None:
    stop = threading.Event()
    errors: list[Exception] = []

    def on_error(exc: Exception) -> None:
        errors.append(exc)
        if len(errors) == 2:
            stop.set()

    with caplog.at_level(logging.ERROR):
        run_forever(_Boom(), stop, poll_seconds=0, on_error=on_error)  # type: ignore[arg-type]
    assert len(errors) == 2
    assert "RuntimeError" in caplog.text and "secret-value-123" not in caplog.text


class _NoRunner:
    def run(self, job, ctx, secrets) -> JobResult:  # pragma: no cover - no job is queued
        raise AssertionError


def test_worker_counts_and_logs_scheduled_failures(caplog) -> None:
    stop = threading.Event()
    calls = []

    class Boom:
        def maybe_tick(self):
            calls.append(1)
            stop.set()
            raise RuntimeError("secret-value-123")

    repo = InMemoryRepository()
    worker = Worker(InMemoryJobQueue(repo), repo, _NoRunner(), scheduled=Boom(),  # type: ignore[arg-type]
                    sleep=lambda _s: None, clock=lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    with caplog.at_level(logging.ERROR):
        worker.run_forever(stop)
    assert worker.scheduled_failures == 1 and "RuntimeError" in caplog.text and "secret-value-123" not in caplog.text
