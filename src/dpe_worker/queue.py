"""Job queue protocol and the in-memory queue (docs/contracts/state-backend.md).

The in-memory queue is for tests and local mode. ``queue_pg.PostgresJobQueue`` claims with
``FOR UPDATE SKIP LOCKED``. Both hold a job in at most one worker.

Tenant binding: ``enqueue`` and ``get_for_run`` take the tenant from the context. ``get`` and ``request_cancel``
accept an optional ``tenant_id``; with it, another tenant's job looks like a missing one. Workers claim across
tenants and then act with the job's own tenant context.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol
from uuid import uuid4

from dpe.tenancy import TenantContext
from dpe_store.memory import TenantSuspendedError
from dpe_store.protocol import ConflictError, Repository
from dpe_worker.models import ACTIVE_JOB_STATUSES, FINAL_JOB_STATUSES, Job, JobStatus

DEFAULT_MAX_ATTEMPTS = 3


class JobNotFoundError(LookupError):
    """The run or job does not exist for this tenant. Another tenant's id raises the same error."""


Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobQueue(Protocol):
    def enqueue(self, run_id: str, ctx: TenantContext, *, account_id: str | None = None,
                max_attempts: int | None = None) -> Job: ...

    def claim(self, worker_id: str) -> Job | None: ...

    def heartbeat(self, job_id: str) -> bool: ...

    def complete(self, job_id: str, status: JobStatus, error: str | None = None) -> None: ...

    def request_cancel(self, job_id: str, tenant_id: str | None = None) -> Job | None: ...

    def get(self, job_id: str, tenant_id: str | None = None) -> Job | None: ...

    def get_for_run(self, tenant_id: str, run_id: str) -> Job | None: ...

    def requeue(self, job_id: str, delay_seconds: float, error: str | None = None) -> None: ...

    def recover_stale(self, stale_before: datetime, worker_id: str | None = None) -> list[Job]: ...

    def resolve_interrupted(self, job_id: str, status: JobStatus) -> None: ...


def ensure_tenant_writable(repository: Repository, ctx: TenantContext) -> None:
    """Raise ``TenantSuspendedError`` when the context or the stored tenant is suspended."""
    tenant = repository.platform.tenants.get(ctx.tenant_id)
    if ctx.is_suspended or (tenant is not None and tenant.status.value == "suspended"):
        raise TenantSuspendedError("tenant_suspended")


def snapshot_run(repository: Repository, ctx: TenantContext, run_id: str,
                 account_id: str | None) -> tuple[str, str | None]:
    """Return ``(action, account_id)`` for a run of this tenant. Raises ``JobNotFoundError`` otherwise."""
    tenant_repo = repository.for_tenant(ctx)
    run = tenant_repo.runs.get(run_id)
    if run is None:
        raise JobNotFoundError("run not found")
    if account_id is None:
        environment = tenant_repo.environments.get(run.environment_id)
        account_id = environment.account_id if environment is not None else None
    return run.action.value, account_id


class InMemoryJobQueue:
    """Thread-safe queue. ``repository`` is used for the run ownership check at enqueue."""

    def __init__(self, repository: Repository, clock: Clock = utcnow,
                 default_max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> None:
        self._repository = repository
        self._clock = clock
        self._default_max_attempts = default_max_attempts
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []

    def enqueue(self, run_id: str, ctx: TenantContext, *, account_id: str | None = None,
                max_attempts: int | None = None) -> Job:
        ensure_tenant_writable(self._repository, ctx)
        action, account = snapshot_run(self._repository, ctx, run_id, account_id)
        limit = self._default_max_attempts if max_attempts is None else max_attempts
        if limit < 0:
            raise ValueError("max_attempts must not be negative")
        now = self._clock()
        with self._lock:
            for existing in self._jobs.values():
                if existing.tenant_id == ctx.tenant_id and existing.run_id == run_id \
                        and existing.status in ACTIVE_JOB_STATUSES:
                    raise ConflictError("run already has an active job")
            job = Job(id=str(uuid4()), tenant_id=ctx.tenant_id, run_id=run_id, action=action, account_id=account,
                      status=JobStatus.queued, worker_id=None, heartbeat_at=None, attempts=0, max_attempts=limit,
                      next_attempt_at=now, cancel_requested=False, last_error=None, requested_by=ctx.user_id,
                      requested_role=ctx.role.value, created_at=now, updated_at=now)
            self._jobs[job.id] = job
            self._order.append(job.id)
            return job

    def claim(self, worker_id: str) -> Job | None:
        now = self._clock()
        with self._lock:
            for job_id in self._order:
                job = self._jobs[job_id]
                if job.status == JobStatus.queued and job.next_attempt_at <= now:
                    claimed = replace(job, status=JobStatus.running, worker_id=worker_id, heartbeat_at=now,
                                      attempts=job.attempts + 1, updated_at=now)
                    self._jobs[job_id] = claimed
                    return claimed
        return None

    def heartbeat(self, job_id: str) -> bool:
        now = self._clock()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != JobStatus.running:
                return False
            self._jobs[job_id] = replace(job, heartbeat_at=now, updated_at=now)
            return True

    def complete(self, job_id: str, status: JobStatus, error: str | None = None) -> None:
        self._update(job_id, status=status, **({"last_error": error} if error is not None else {}))

    def request_cancel(self, job_id: str, tenant_id: str | None = None) -> Job | None:
        now = self._clock()
        with self._lock:
            job = self._visible(job_id, tenant_id)
            if job is None:
                return None
            if job.status == JobStatus.queued:
                job = replace(job, status=JobStatus.cancelled, cancel_requested=True, updated_at=now)
            elif job.status in (JobStatus.running, JobStatus.interrupted):
                job = replace(job, cancel_requested=True, updated_at=now)
            self._jobs[job_id] = job
            return job

    def get(self, job_id: str, tenant_id: str | None = None) -> Job | None:
        with self._lock:
            return self._visible(job_id, tenant_id)

    def get_for_run(self, tenant_id: str, run_id: str) -> Job | None:
        with self._lock:
            found = [self._jobs[i] for i in self._order
                     if self._jobs[i].tenant_id == tenant_id and self._jobs[i].run_id == run_id]
            return found[-1] if found else None

    def requeue(self, job_id: str, delay_seconds: float, error: str | None = None) -> None:
        now = self._clock()
        self._update(job_id, status=JobStatus.queued, next_attempt_at=now + timedelta(seconds=delay_seconds),
                     worker_id=None, heartbeat_at=None, last_error=error)

    def recover_stale(self, stale_before: datetime, worker_id: str | None = None) -> list[Job]:
        now = self._clock()
        with self._lock:
            for job_id in self._order:
                job = self._jobs[job_id]
                if job.status != JobStatus.running:
                    continue
                stale = job.heartbeat_at is None or job.heartbeat_at < stale_before
                if stale or (worker_id is not None and job.worker_id == worker_id):
                    self._jobs[job_id] = replace(job, status=JobStatus.interrupted, updated_at=now)
            return [self._jobs[i] for i in self._order if self._jobs[i].status == JobStatus.interrupted]

    def resolve_interrupted(self, job_id: str, status: JobStatus) -> None:
        if status not in (JobStatus.queued, JobStatus.needs_review):
            raise ValueError("an interrupted job resolves to queued or needs_review")
        now = self._clock()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != JobStatus.interrupted:
                return
            changes: dict[str, Any] = {"status": status, "updated_at": now}
            if status == JobStatus.queued:
                changes.update(next_attempt_at=now, worker_id=None, heartbeat_at=None)
            self._jobs[job_id] = replace(job, **changes)

    def _visible(self, job_id: str, tenant_id: str | None) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or (tenant_id is not None and job.tenant_id != tenant_id):
            return None
        return job

    def _update(self, job_id: str, **changes: Any) -> None:
        now = self._clock()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFoundError("job not found")
            if job.status in FINAL_JOB_STATUSES and changes.get("status") not in FINAL_JOB_STATUSES:
                return  # a final job is never reopened
            self._jobs[job_id] = replace(job, updated_at=now, **changes)
