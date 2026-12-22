"""Tenant-bound entry points for the control plane."""
from __future__ import annotations

from dpe.tenancy import TenantContext
from dpe_store.models import TERMINAL_RUN_STATUSES, RunStatus
from dpe_store.protocol import Repository
from dpe_worker.models import JobStatus
from dpe_worker.queue import JobQueue, ensure_tenant_writable


def cancel_run(queue: JobQueue, repository: Repository, ctx: TenantContext, run_id: str) -> bool:
    """Cancel the run's job. Returns False for a missing run, another tenant's run, or a job that already ended.

    A queued job is cancelled at once and its run moves to ``cancelled``. A running job gets the cancel flag: its
    worker terminates the child and ends job and run as ``cancelled``. A suspended tenant cannot cancel
    (``TenantSuspendedError``).
    """
    ensure_tenant_writable(repository, ctx)
    tenant_repo = repository.for_tenant(ctx)
    run = tenant_repo.runs.get(run_id)
    if run is None or run.status in TERMINAL_RUN_STATUSES:
        return False
    job = queue.get_for_run(ctx.tenant_id, run_id)
    if job is None or job.status not in (JobStatus.queued, JobStatus.running, JobStatus.interrupted):
        return False
    updated = queue.request_cancel(job.id, ctx.tenant_id)
    if updated is not None and updated.status == JobStatus.cancelled and run.status == RunStatus.queued:
        tenant_repo.runs.transition(run_id, RunStatus.cancelled)
    return updated is not None
