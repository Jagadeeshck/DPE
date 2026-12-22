"""Job, result and retry types of the worker (docs/contracts/state-backend.md)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus

ACCOUNT_MISMATCH = "account_mismatch"
STATE_BACKEND_UNAVAILABLE = "state_backend_unavailable"
SECRET_UNAVAILABLE = "secret_unavailable"
VALIDATION_FAILED = "validation_failed"
TERRAFORM_FAILED = "terraform_failed"
INTERNAL_ERROR = "internal_error"
PRE_RUN_ERROR_CODES = frozenset({ACCOUNT_MISMATCH, STATE_BACKEND_UNAVAILABLE, SECRET_UNAVAILABLE})


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    interrupted = "interrupted"
    needs_review = "needs_review"


# A job in one of these states is never claimed or requeued again by the queue.
FINAL_JOB_STATUSES = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled, JobStatus.needs_review})
ACTIVE_JOB_STATUSES = frozenset({JobStatus.queued, JobStatus.running, JobStatus.interrupted})


@dataclass(frozen=True)
class Job:
    """One queued execution of a Deployment_Run. ``account_id`` is the account the run was requested for."""
    id: str
    tenant_id: str
    run_id: str
    action: str
    account_id: str | None
    status: JobStatus
    worker_id: str | None
    heartbeat_at: datetime | None
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    cancel_requested: bool
    last_error: str | None
    requested_by: str
    requested_role: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class JobResult:
    """Outcome of ``JobRunner.run``. ``error_code`` is set when ``ok`` is false and ``cancelled`` is false."""
    ok: bool
    error_code: str | None = None
    retryable: bool = False
    outputs: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    cancelled: bool = False
    change_started: bool = False  # terraform apply or destroy had started, so the account may have changed


@dataclass(frozen=True)
class RetryPolicy:
    """``max_attempts`` is the retry limit N: a job that fails with a retryable error every time runs N + 1 times."""
    max_attempts: int = 3
    base_delay: float = 2.0
    factor: float = 2.0
    max_delay: float = 300.0

    def delay(self, attempt: int) -> float:
        """Backoff in seconds after ``attempt`` executions (1 for the first)."""
        exponent = max(attempt - 1, 0)
        try:
            return min(self.max_delay, self.base_delay * (self.factor ** exponent))
        except OverflowError:
            return self.max_delay

    def should_retry(self, attempts: int, retryable: bool, max_attempts: int | None = None) -> bool:
        """``attempts`` is the number of executions so far. Retry only retryable failures within the limit."""
        limit = self.max_attempts if max_attempts is None else max_attempts
        return retryable and attempts <= limit


def job_context(job: Job) -> TenantContext:
    """Rebuild the TenantContext of the job's requester. Workers run with the run's tenant (multitenancy rule 9)."""
    return TenantContext(
        tenant_id=job.tenant_id,
        user_id=job.requested_by,
        role=Role(job.requested_role),
        tenant_status=TenantStatus.active,
        actor_type=ActorType.system,
    )
