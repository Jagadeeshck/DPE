"""In-memory SRE repository (contract 1.11.0). Wired into ``InMemoryTenantRepository`` by memory.py."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4
from dpe_store.models import TenantRecord
from dpe_store.models_ext import (
    SRE_BOOKKEEPING_KINDS,
    SRE_CONFIG_KINDS,
    SRE_RECORD_KINDS,
    SreConfigRecord,
    SreRecord,
    SreState,
    StandingApprovalRecord,
)
from dpe_store.protocol import StoreError
if TYPE_CHECKING:
    from dpe_store.memory import _Scope
def _now() -> datetime:
    return datetime.now(timezone.utc)
def _new_id() -> str:
    return str(uuid4())
class _StateRow(TenantRecord):
    shift_start: datetime | None = None
    alert_volume: int = 0
    alert_suppressed: int = 0
def check_kind(kind: str, allowed: frozenset[str]) -> None:
    if kind not in allowed:
        raise StoreError("unknown SRE record kind")
class _SreRepo:
    CONFIGS, RECORDS, APPROVALS, STATE = "sre_configs", "sre_records", "standing_approvals", "sre_state"
    def __init__(self, scope: _Scope) -> None:
        self.s = scope
    # -- configs ----------------------------------------------------------------------------------------------
    def config_list(self, kind: str) -> list[SreConfigRecord]:
        check_kind(kind, SRE_CONFIG_KINDS)
        return self.s.list(self.CONFIGS, SreConfigRecord, lambda r: r.kind == kind)
    def config_get(self, kind: str, item_id: str) -> SreConfigRecord | None:
        return next((r for r in self.config_list(kind) if r.item_id == item_id), None)
    def config_put(self, kind: str, item_id: str, body: dict[str, Any]) -> SreConfigRecord:
        def op() -> SreConfigRecord:
            now, existing = _now(), self.config_get(kind, item_id)
            fresh = {"body": dict(body), "sync_state": "pending", "sync_error": None, "pending_delete": False,
                     "updated_at": now, "synced_at": None if existing is None else existing.synced_at}
            if existing is None:
                record = SreConfigRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, kind=kind,  # type: ignore[arg-type]
                                         item_id=item_id, **fresh)
            else:
                record = existing.model_copy(update=fresh)
            self.s.put(self.CONFIGS, record)
            return record
        return self.s.mutate(op)
    def config_mark_delete(self, kind: str, item_id: str) -> SreConfigRecord | None:
        def op() -> SreConfigRecord | None:
            existing = self.config_get(kind, item_id)
            if existing is None:
                return None
            record = existing.model_copy(update={"pending_delete": True, "sync_state": "pending",
                                                 "sync_error": None, "updated_at": _now()})
            self.s.put(self.CONFIGS, record)
            return record
        return self.s.mutate(op)
    def config_mark(self, kind: str, item_id: str, error: str | None = None) -> SreConfigRecord | None:
        with self.s.data.lock:
            existing = self.config_get(kind, item_id)
            if existing is None:
                return None
            now = _now()
            if error is None and existing.pending_delete:
                del self.s.data.table(self.CONFIGS)[existing.id]
                return existing
            if error is None:
                update: dict[str, Any] = {"sync_state": "synced", "sync_error": None, "synced_at": now,
                                          "sync_attempts": existing.sync_attempts + 1}
            else:
                update = {"sync_state": "sync_failed", "sync_error": error[:200],
                          "sync_attempts": existing.sync_attempts + 1}
            record = existing.model_copy(update={**update, "updated_at": now})
            self.s.put(self.CONFIGS, record)
            return record
    # -- documents --------------------------------------------------------------------------------------------
    def _record_op(self, kind: str, fn: Any) -> Any:
        check_kind(kind, SRE_RECORD_KINDS)
        if kind in SRE_BOOKKEEPING_KINDS:
            with self.s.data.lock:
                return fn()
        return self.s.mutate(fn)
    def record_put(self, kind: str, item_id: str, body: dict[str, Any]) -> SreRecord:
        def op() -> SreRecord:
            existing = self.record_get(kind, item_id)
            record = (existing.model_copy(update={"body": dict(body)}) if existing is not None else
                      SreRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), kind=kind,  # type: ignore[arg-type]
                                item_id=item_id, body=dict(body)))
            self.s.put(self.RECORDS, record)
            return record
        return self._record_op(kind, op)
    def record_get(self, kind: str, item_id: str) -> SreRecord | None:
        return next((r for r in self.record_list(kind) if r.item_id == item_id), None)
    def record_list(self, kind: str) -> list[SreRecord]:
        check_kind(kind, SRE_RECORD_KINDS)
        return self.s.list(self.RECORDS, SreRecord, lambda r: r.kind == kind)
    def record_delete(self, kind: str, item_id: str) -> bool:
        def op() -> bool:
            existing = self.record_get(kind, item_id)
            if existing is None:
                return False
            del self.s.data.table(self.RECORDS)[existing.id]
            return True
        return bool(self._record_op(kind, op))
    # -- standing approvals -----------------------------------------------------------------------------------
    def approval_create(self, scope: dict[str, Any], risk_ceiling: str, expires_at: datetime, max_uses: int,
                        created_by: str, approval_id: str | None = None) -> StandingApprovalRecord:
        def op() -> StandingApprovalRecord:
            record = StandingApprovalRecord(
                id=approval_id or _new_id(), tenant_id=self.s.tenant_id, created_at=_now(), scope=dict(scope),
                risk_ceiling=risk_ceiling, expires_at=expires_at, max_uses=max_uses, created_by=created_by)  # type: ignore[arg-type]
            self.s.put(self.APPROVALS, record)
            return record
        return self.s.mutate(op)
    def approval_get(self, approval_id: str) -> StandingApprovalRecord | None:
        return self.s.get(self.APPROVALS, approval_id, StandingApprovalRecord)
    def approval_list(self) -> list[StandingApprovalRecord]:
        return self.s.list(self.APPROVALS, StandingApprovalRecord)
    def approval_update(self, approval_id: str, **fields: Any) -> StandingApprovalRecord | None:
        if {"id", "tenant_id", "uses"} & set(fields):
            raise StoreError("id, tenant_id and uses cannot be changed")
        def op() -> StandingApprovalRecord | None:
            existing = self.approval_get(approval_id)
            if existing is None:
                return None
            record = existing.model_copy(update=fields)
            self.s.put(self.APPROVALS, record)
            return record
        return self.s.mutate(op)
    def approval_delete(self, approval_id: str) -> bool:
        def op() -> bool:
            if self.approval_get(approval_id) is None:
                return False
            del self.s.data.table(self.APPROVALS)[approval_id]
            return True
        return bool(self.s.mutate(op))
    def approval_consume(self, approval_id: str, now: datetime) -> StandingApprovalRecord | None:
        def op() -> StandingApprovalRecord | None:
            row = self.approval_get(approval_id)
            if row is None or row.expires_at <= now or row.uses >= row.max_uses:
                return None
            updated = row.model_copy(update={"uses": row.uses + 1})
            self.s.put(self.APPROVALS, updated)
            return updated
        return self.s.mutate(op)
    # -- state ------------------------------------------------------------------------------------------------
    def _row(self) -> _StateRow:
        row = self.s.data.table(self.STATE).get(self.s.tenant_id)
        if isinstance(row, _StateRow) and row.tenant_id == self.s.tenant_id:
            return row
        return _StateRow(id=self.s.tenant_id, tenant_id=self.s.tenant_id, created_at=_now())
    def _save(self, row: _StateRow) -> None:
        self.s.data.table(self.STATE)[self.s.tenant_id] = row
    @staticmethod
    def _state(row: _StateRow) -> SreState:
        return SreState(shift_start=row.shift_start, alert_volume=row.alert_volume,
                        alert_suppressed=row.alert_suppressed)
    def state_get(self) -> SreState:
        with self.s.data.lock:
            return self._state(self._row())
    def state_set_shift_start(self, value: datetime | None) -> None:
        with self.s.data.lock:
            self._save(self._row().model_copy(update={"shift_start": value}))
    def state_add_alert_counts(self, volume: int, suppressed: int) -> SreState:
        with self.s.data.lock:
            row = self._row()
            row = row.model_copy(update={"alert_volume": row.alert_volume + volume,
                                         "alert_suppressed": row.alert_suppressed + suppressed})
            self._save(row)
            return self._state(row)
