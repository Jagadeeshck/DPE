"""PostgreSQL job queue (table ``jobs``, migration 0005).

Enqueue runs as ``dpe_app`` with ``app.tenant_id`` set, so row-level security still isolates tenants. Claim,
heartbeat, completion and recovery run as ``dpe_platform``, which has its own ``platform_access`` policy on ``jobs``
(select and update only). Claiming uses ``FOR UPDATE SKIP LOCKED``: a job is held by at most one worker.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from dpe.tenancy import TenantContext
from dpe_store.postgres import PostgresRepository, _Scope
from dpe_store.protocol import ConflictError
from dpe_worker.models import ACTIVE_JOB_STATUSES, FINAL_JOB_STATUSES, Job, JobStatus
from dpe_worker.queue import DEFAULT_MAX_ATTEMPTS, Clock, JobNotFoundError, snapshot_run, utcnow

_ACTIVE = tuple(s.value for s in ACTIVE_JOB_STATUSES)
_FINAL = tuple(s.value for s in FINAL_JOB_STATUSES)


def _uid(value: str | None) -> str | None:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError):
        return None


def _job(row: Any) -> Job:
    m = row._mapping
    return Job(
        id=str(m["id"]), tenant_id=str(m["tenant_id"]), run_id=str(m["run_id"]), action=m["action"],
        account_id=str(m["account_id"]) if m["account_id"] is not None else None, status=JobStatus(m["status"]),
        worker_id=m["worker_id"], heartbeat_at=m["heartbeat_at"], attempts=m["attempts"],
        max_attempts=m["max_attempts"], next_attempt_at=m["next_attempt_at"], cancel_requested=m["cancel_requested"],
        last_error=m["last_error"], requested_by=m["requested_by"], requested_role=m["requested_role"],
        created_at=m["created_at"], updated_at=m["updated_at"])


class PostgresJobQueue:
    def __init__(self, repository: PostgresRepository, clock: Clock = utcnow,
                 default_max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> None:
        self._repo = repository
        self._clock = clock
        self._default_max_attempts = default_max_attempts

    def _platform(self):
        return self._repo._session(self._repo.platform_role)

    def enqueue(self, run_id: str, ctx: TenantContext, *, account_id: str | None = None,
                max_attempts: int | None = None) -> Job:
        action, account = snapshot_run(self._repo, ctx, run_id, account_id)
        limit = self._default_max_attempts if max_attempts is None else max_attempts
        if limit < 0:
            raise ValueError("max_attempts must not be negative")
        now = self._clock()
        values = {"id": str(uuid4()), "t": ctx.tenant_id, "run": run_id, "action": action, "account": account,
                  "max": limit, "now": now, "by": ctx.user_id, "role": ctx.role.value}
        with _Scope(self._repo, ctx).write() as conn:  # tenant lock, suspended check, RLS under dpe_app
            active = conn.execute(
                text("SELECT 1 FROM jobs WHERE tenant_id = :t AND run_id = :run AND status = ANY(:active) LIMIT 1"),
                {"t": ctx.tenant_id, "run": run_id, "active": list(_ACTIVE)}).first()
            if active is not None:
                raise ConflictError("run already has an active job")
            row = conn.execute(text(
                "INSERT INTO jobs (id, tenant_id, run_id, action, account_id, status, attempts, max_attempts, "
                "next_attempt_at, cancel_requested, requested_by, requested_role, created_at, updated_at) "
                "VALUES (:id, :t, :run, :action, :account, 'queued', 0, :max, :now, false, :by, :role, :now, :now) "
                "RETURNING *"), values).one()
        return _job(row)

    def claim(self, worker_id: str) -> Job | None:
        now = self._clock()
        with self._platform() as conn:
            row = conn.execute(text(
                "UPDATE jobs SET status = 'running', worker_id = :w, heartbeat_at = :now, attempts = attempts + 1, "
                "updated_at = :now WHERE id = (SELECT id FROM jobs WHERE status = 'queued' "
                "AND next_attempt_at <= :now ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *"),
                {"w": worker_id, "now": now}).first()
        return _job(row) if row is not None else None

    def heartbeat(self, job_id: str) -> bool:
        jid = _uid(job_id)
        if jid is None:
            return False
        now = self._clock()
        with self._platform() as conn:
            row = conn.execute(text("UPDATE jobs SET heartbeat_at = :now, updated_at = :now "
                                    "WHERE id = :id AND status = 'running' RETURNING id"),
                               {"id": jid, "now": now}).first()
        return row is not None

    def complete(self, job_id: str, status: JobStatus, error: str | None = None) -> None:
        self._write(job_id, "status = :status, last_error = coalesce(:error, last_error), updated_at = :now",
                    {"status": status.value, "error": error}, final_only=status in FINAL_JOB_STATUSES)

    def request_cancel(self, job_id: str, tenant_id: str | None = None) -> Job | None:
        jid, tid = _uid(job_id), (_uid(tenant_id) if tenant_id is not None else None)
        if jid is None or (tenant_id is not None and tid is None):
            return None
        now = self._clock()
        with self._platform() as conn:
            row = conn.execute(text(
                "UPDATE jobs SET status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END, "
                "cancel_requested = CASE WHEN status IN ('queued', 'running', 'interrupted') THEN true "
                "ELSE cancel_requested END, updated_at = :now "
                "WHERE id = :id AND (CAST(:t AS uuid) IS NULL OR tenant_id = CAST(:t AS uuid)) RETURNING *"),
                {"id": jid, "t": tid, "now": now}).first()
        return _job(row) if row is not None else None

    def get(self, job_id: str, tenant_id: str | None = None) -> Job | None:
        jid, tid = _uid(job_id), (_uid(tenant_id) if tenant_id is not None else None)
        if jid is None or (tenant_id is not None and tid is None):
            return None
        with self._platform() as conn:
            row = conn.execute(text("SELECT * FROM jobs WHERE id = :id "
                                    "AND (CAST(:t AS uuid) IS NULL OR tenant_id = CAST(:t AS uuid))"),
                               {"id": jid, "t": tid}).first()
        return _job(row) if row is not None else None

    def get_for_run(self, tenant_id: str, run_id: str) -> Job | None:
        tid, rid = _uid(tenant_id), _uid(run_id)
        if tid is None or rid is None:
            return None
        with self._platform() as conn:
            row = conn.execute(text("SELECT * FROM jobs WHERE tenant_id = :t AND run_id = :r "
                                    "ORDER BY created_at DESC, id DESC LIMIT 1"), {"t": tid, "r": rid}).first()
        return _job(row) if row is not None else None

    def requeue(self, job_id: str, delay_seconds: float, error: str | None = None) -> None:
        now = self._clock()
        self._write(job_id, "status = 'queued', next_attempt_at = :next, worker_id = NULL, heartbeat_at = NULL, "
                    "last_error = :error, updated_at = :now",
                    {"next": now + timedelta(seconds=delay_seconds), "error": error}, final_only=False)

    def recover_stale(self, stale_before: datetime, worker_id: str | None = None) -> list[Job]:
        now = self._clock()
        with self._platform() as conn:
            conn.execute(text(
                "UPDATE jobs SET status = 'interrupted', updated_at = :now WHERE status = 'running' AND "
                "(heartbeat_at IS NULL OR heartbeat_at < :before "
                "OR (CAST(:w AS text) IS NOT NULL AND worker_id = :w))"),
                {"now": now, "before": stale_before, "w": worker_id})
            rows = conn.execute(text("SELECT * FROM jobs WHERE status = 'interrupted' ORDER BY created_at, id")).all()
        return [_job(r) for r in rows]

    def resolve_interrupted(self, job_id: str, status: JobStatus) -> None:
        if status not in (JobStatus.queued, JobStatus.needs_review):
            raise ValueError("an interrupted job resolves to queued or needs_review")
        jid = _uid(job_id)
        if jid is None:
            return
        now = self._clock()
        sets = "status = :status, updated_at = :now"
        if status == JobStatus.queued:
            sets += ", next_attempt_at = :now, worker_id = NULL, heartbeat_at = NULL"
        with self._platform() as conn:
            conn.execute(text(f"UPDATE jobs SET {sets} WHERE id = :id AND status = 'interrupted'"),
                         {"id": jid, "status": status.value, "now": now})

    def _write(self, job_id: str, sets: str, params: dict[str, Any], final_only: bool) -> None:
        """Update one job. A final job is never reopened: a non-final target skips rows already final."""
        jid = _uid(job_id)
        if jid is None:
            raise JobNotFoundError("job not found")
        guard = "" if final_only else " AND status <> ALL(:final)"
        with self._platform() as conn:
            row = conn.execute(text(f"UPDATE jobs SET {sets} WHERE id = :id{guard} RETURNING id"),
                               {"id": jid, "now": self._clock(), "final": list(_FINAL), **params}).first()
            if row is None and conn.execute(text("SELECT 1 FROM jobs WHERE id = :id"), {"id": jid}).first() is None:
                raise JobNotFoundError("job not found")
