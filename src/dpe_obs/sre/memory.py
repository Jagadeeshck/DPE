"""In-memory, tenant-bound store for SRE records (decision 1: no migration in this run).

``for_tenant(ctx)`` returns a view bound to one tenant. Another tenant's id behaves like a missing id: ``get``,
``update`` and ``delete`` return ``None``. A suspended tenant cannot write schedules, approvals or runbooks.
Triage and handover records are system bookkeeping, like audit events, so they stay writable while suspended.
"""

from __future__ import annotations
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Generic, TypeVar
from pydantic import BaseModel
from dpe.tenancy import TenantContext
from dpe_obs.sre.models import HandoverReport, OnCallSchedule, Runbook, StandingApproval, TriageRecord

T = TypeVar("T", bound=BaseModel)
_PROTECTED = frozenset({"id", "tenant_id"})


class _Data:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.tables: dict[str, dict[str, dict[str, BaseModel]]] = {}
        self.shift_start: dict[str, datetime] = {}


class _Collection(Generic[T]):
    def __init__(self, data: _Data, ctx: TenantContext, table: str, guarded: bool = True) -> None:
        self._data, self._ctx, self._table, self._guarded = data, ctx, table, guarded

    def _rows(self) -> dict[str, BaseModel]:
        return self._data.tables.setdefault(self._table, {}).setdefault(self._ctx.tenant_id, {})

    def _check_write(self) -> None:
        if self._guarded and self._ctx.is_suspended:
            raise PermissionError("suspended tenants are read-only")

    def create(self, record: T) -> T:
        """Store a record. The id is generated when empty. A record for another tenant is refused."""
        self._check_write()
        claimed = getattr(record, "tenant_id", "")
        if claimed and claimed != self._ctx.tenant_id:
            raise PermissionError("tenant_id does not match the caller's tenant")
        with self._data.lock:
            record_id = getattr(record, "id", "") or uuid.uuid4().hex
            stored = record.model_copy(update={"id": record_id, "tenant_id": self._ctx.tenant_id}, deep=True)
            self._rows()[record_id] = stored
            return stored.model_copy(deep=True)

    def get(self, record_id: str) -> T | None:
        with self._data.lock:
            row = self._rows().get(record_id)
            return row.model_copy(deep=True) if row is not None else None  # type: ignore[return-value]

    def list(self) -> list[T]:
        with self._data.lock:
            return [r.model_copy(deep=True) for r in self._rows().values()]  # type: ignore[misc]

    def update(self, record_id: str, **changes: Any) -> T | None:
        if _PROTECTED & set(changes):
            raise ValueError("id and tenant_id cannot be changed")
        self._check_write()
        with self._data.lock:
            row = self._rows().get(record_id)
            if row is None:
                return None
            updated = row.model_copy(update=changes, deep=True)
            self._rows()[record_id] = updated
            return updated.model_copy(deep=True)  # type: ignore[return-value]

    def delete(self, record_id: str) -> bool:
        self._check_write()
        with self._data.lock:
            return self._rows().pop(record_id, None) is not None


class _Approvals(_Collection[StandingApproval]):
    def consume(self, approval_id: str, now: datetime) -> StandingApproval | None:
        """Use one approval once, atomically. ``None`` when missing, expired or out of uses."""
        self._check_write()
        with self._data.lock:
            row = self._rows().get(approval_id)
            if row is None:
                return None
            assert isinstance(row, StandingApproval)
            if row.expires_at <= now or row.uses >= row.max_uses:
                return None
            updated = row.model_copy(update={"uses": row.uses + 1})
            self._rows()[approval_id] = updated
            return updated.model_copy(deep=True)


class SreRepositoryView:
    """The tenant-bound view returned by ``InMemorySreRepository.for_tenant``."""

    def __init__(self, data: _Data, ctx: TenantContext) -> None:
        self._data, self._ctx = data, ctx
        self.oncall_schedules: _Collection[OnCallSchedule] = _Collection(data, ctx, "oncall_schedules")
        self.standing_approvals = _Approvals(data, ctx, "standing_approvals")
        self.runbooks: _Collection[Runbook] = _Collection(data, ctx, "runbooks")
        self.handover_reports: _Collection[HandoverReport] = _Collection(data, ctx, "handover_reports", guarded=False)
        self.triage: _Collection[TriageRecord] = _Collection(data, ctx, "triage", guarded=False)

    def get_shift_start(self) -> datetime | None:
        with self._data.lock:
            return self._data.shift_start.get(self._ctx.tenant_id)

    def set_shift_start(self, value: datetime | None) -> None:
        with self._data.lock:
            if value is None:
                self._data.shift_start.pop(self._ctx.tenant_id, None)
            else:
                self._data.shift_start[self._ctx.tenant_id] = value


class InMemorySreRepository:
    def __init__(self) -> None:
        self._data = _Data()

    def for_tenant(self, ctx: TenantContext) -> SreRepositoryView:
        return SreRepositoryView(self._data, ctx)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
