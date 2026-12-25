"""SRE records on the shared repository (``tenant_repo.sre``), so the API and the scheduled worker see the same data.
``RepositorySre.for_tenant(ctx)`` returns the same view as ``InMemorySreRepository`` (schedules, standing approvals,
runbooks, handover reports, triage, shift start), backed by the ``Repository`` of the process. A suspended tenant
cannot write schedules, approvals or runbooks: the store's ``TenantSuspendedError`` becomes ``PermissionError``,
like in the in-memory view. ``consume`` is atomic in the store (a conditional UPDATE in PostgreSQL).
``dpe_obs`` does not import ``dpe_store``; the store is reached through duck-typed calls.
"""
from __future__ import annotations
import uuid
from datetime import datetime
from typing import Any, Callable, Generic, TypeVar
from pydantic import BaseModel
from dpe.tenancy import TenantContext
from dpe_obs.sre.models import HandoverReport, OnCallSchedule, Runbook, StandingApproval
from dpe_obs.sre.triage_store import StoreTriage
T = TypeVar("T", bound=BaseModel)
_PROTECTED = frozenset({"id", "tenant_id"})
def _guard(fn: Callable[[], Any]) -> Any:
    """Run a store write. A suspended tenant is a ``PermissionError``, the in-memory contract."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - only the store's suspension error is translated
        if type(exc).__name__ == "TenantSuspendedError":
            raise PermissionError("suspended tenants are read-only") from None
        raise
class _Docs(Generic[T]):
    """One JSON document kind of ``tenant_repo.sre`` as a collection of ``model`` objects."""
    def __init__(self, sre: Any, ctx: TenantContext, kind: str, model: type[T]) -> None:
        self._sre, self._ctx, self._kind, self._model = sre, ctx, kind, model
    def _build(self, record: Any) -> T:
        return self._model.model_validate({**record.body, "id": record.item_id, "tenant_id": self._ctx.tenant_id})
    def create(self, record: T) -> T:
        claimed = getattr(record, "tenant_id", "")
        if claimed and claimed != self._ctx.tenant_id:
            raise PermissionError("tenant_id does not match the caller's tenant")
        record_id = getattr(record, "id", "") or uuid.uuid4().hex
        stored = record.model_copy(update={"id": record_id, "tenant_id": self._ctx.tenant_id}, deep=True)
        body = stored.model_dump(mode="json", exclude={"id", "tenant_id"})
        return self._build(_guard(lambda: self._sre.record_put(self._kind, record_id, body)))
    def get(self, record_id: str) -> T | None:
        found = self._sre.record_get(self._kind, record_id)
        return self._build(found) if found is not None else None
    def list(self) -> list[T]:
        return [self._build(r) for r in self._sre.record_list(self._kind)]
    def update(self, record_id: str, **changes: Any) -> T | None:
        if _PROTECTED & set(changes):
            raise ValueError("id and tenant_id cannot be changed")
        current = self.get(record_id)
        if current is None:
            return None
        updated = current.model_copy(update=changes, deep=True)
        return self.create(updated)
    def delete(self, record_id: str) -> bool:
        return bool(_guard(lambda: self._sre.record_delete(self._kind, record_id)))
class _PersistentApprovals:
    def __init__(self, sre: Any) -> None:
        self._sre = sre
    @staticmethod
    def _model(row: Any) -> StandingApproval:
        return StandingApproval(id=row.id, tenant_id=row.tenant_id, scope=row.scope, risk_ceiling=row.risk_ceiling,
                                expires_at=row.expires_at, max_uses=row.max_uses, uses=row.uses,
                                created_by=row.created_by, created_at=row.created_at)
    def create(self, record: StandingApproval) -> StandingApproval:
        row = _guard(lambda: self._sre.approval_create(record.scope.model_dump(mode="json"), record.risk_ceiling,
                                                       record.expires_at, record.max_uses, record.created_by))
        return self._model(row)
    def get(self, approval_id: str) -> StandingApproval | None:
        row = self._sre.approval_get(approval_id)
        return self._model(row) if row is not None else None
    def list(self) -> list[StandingApproval]:
        return [self._model(r) for r in self._sre.approval_list()]
    def delete(self, approval_id: str) -> bool:
        return bool(_guard(lambda: self._sre.approval_delete(approval_id)))
    def consume(self, approval_id: str, now: datetime) -> StandingApproval | None:
        """Use one approval once, atomically. ``None`` when missing, expired or out of uses."""
        row = _guard(lambda: self._sre.approval_consume(approval_id, now))
        return self._model(row) if row is not None else None
class RepositorySreView:
    def __init__(self, repository: Any, ctx: TenantContext) -> None:
        tenant_repo = repository.for_tenant(ctx)
        self.store = tenant_repo.sre
        self.oncall_schedules: _Docs[OnCallSchedule] = _Docs(self.store, ctx, "oncall_schedule", OnCallSchedule)
        self.standing_approvals = _PersistentApprovals(self.store)
        self.runbooks: _Docs[Runbook] = _Docs(self.store, ctx, "runbook", Runbook)
        self.handover_reports: _Docs[HandoverReport] = _Docs(self.store, ctx, "handover_report", HandoverReport)
        self.triage = StoreTriage(tenant_repo.triage)
    def get_shift_start(self) -> datetime | None:
        return self.store.state_get().shift_start
    def set_shift_start(self, value: datetime | None) -> None:
        self.store.state_set_shift_start(value)
class RepositorySre:
    """Drop-in for ``InMemorySreRepository`` over a ``Repository`` (memory or PostgreSQL)."""
    def __init__(self, repository: Any) -> None:
        self._repository = repository
    def for_tenant(self, ctx: TenantContext) -> RepositorySreView:
        return RepositorySreView(self._repository, ctx)
