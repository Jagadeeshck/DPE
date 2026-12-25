"""PostgreSQL SRE repository (contract 1.11.0). Wired into ``PostgresTenantRepository`` by postgres.py.
Every statement carries the tenant id and runs in a session with ``app.tenant_id`` set, so row-level security applies
as well. ``approval_consume`` is one conditional UPDATE: PostgreSQL locks the row, re-checks expiry and uses after a
concurrent writer commits, and returns a row only to the caller that really spent a use.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4
from sqlalchemy import text
from dpe_store.models_ext import (
    SRE_BOOKKEEPING_KINDS,
    SRE_CONFIG_KINDS,
    SRE_RECORD_KINDS,
    SreConfigRecord,
    SreRecord,
    SreState,
    StandingApprovalRecord,
)
from dpe_store.postgres_ext import _bookkeeping, _uid
from dpe_store.protocol import StoreError
if TYPE_CHECKING:
    from dpe_store.postgres import _Scope
def _now() -> datetime:
    return datetime.now(timezone.utc)
def _new_id() -> str:
    return str(uuid4())
def _check(kind: str, allowed: frozenset[str]) -> None:
    if kind not in allowed:
        raise StoreError("unknown SRE record kind")
def _json(value: Any) -> str:
    return json.dumps(value, default=str)
class _SreRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope
    def _one(self, conn: Any, table: str, cls: Any, where: str, params: dict[str, Any]) -> Any:
        rows = self.s.list(conn, table, cls, where, params)
        return rows[0] if rows else None
    # -- configs ----------------------------------------------------------------------------------------------
    def config_list(self, kind: str) -> list[SreConfigRecord]:
        _check(kind, SRE_CONFIG_KINDS)
        with self.s.read() as conn:
            return self.s.list(conn, "sre_configs", SreConfigRecord, "kind = :k", {"k": kind})
    def config_get(self, kind: str, item_id: str) -> SreConfigRecord | None:
        _check(kind, SRE_CONFIG_KINDS)
        with self.s.read() as conn:
            return self._one(conn, "sre_configs", SreConfigRecord, "kind = :k AND item_id = :i",
                             {"k": kind, "i": item_id})
    def config_put(self, kind: str, item_id: str, body: dict[str, Any]) -> SreConfigRecord:
        from dpe_store.postgres import _build
        _check(kind, SRE_CONFIG_KINDS)
        with self.s.write() as conn:
            row = conn.execute(text(
                "INSERT INTO sre_configs (id, tenant_id, kind, item_id, body, sync_state, sync_attempts, "
                "pending_delete, created_at, updated_at) VALUES (:id, :t, :k, :i, CAST(:b AS jsonb), 'pending', 0, "
                "false, :n, :n) ON CONFLICT (tenant_id, kind, item_id) DO UPDATE SET body = EXCLUDED.body, "
                "sync_state = 'pending', sync_error = NULL, pending_delete = false, updated_at = EXCLUDED.updated_at "
                "RETURNING *"),
                {"id": _new_id(), "t": self.s.tenant_id, "k": kind, "i": item_id, "b": _json(body), "n": _now()}
            ).one()
            return _build(SreConfigRecord, row)
    def config_mark_delete(self, kind: str, item_id: str) -> SreConfigRecord | None:
        from dpe_store.postgres import _build
        _check(kind, SRE_CONFIG_KINDS)
        with self.s.write() as conn:
            row = conn.execute(text(
                "UPDATE sre_configs SET pending_delete = true, sync_state = 'pending', sync_error = NULL, "
                "updated_at = :n WHERE tenant_id = :t AND kind = :k AND item_id = :i RETURNING *"),
                {"t": self.s.tenant_id, "k": kind, "i": item_id, "n": _now()}).first()
            return _build(SreConfigRecord, row) if row is not None else None
    def config_mark(self, kind: str, item_id: str, error: str | None = None) -> SreConfigRecord | None:
        from dpe_store.postgres import _build
        _check(kind, SRE_CONFIG_KINDS)
        params = {"t": self.s.tenant_id, "k": kind, "i": item_id, "n": _now()}
        with _bookkeeping(self.s) as conn:
            if error is None:
                row = conn.execute(text(
                    "DELETE FROM sre_configs WHERE tenant_id = :t AND kind = :k AND item_id = :i "
                    "AND pending_delete RETURNING *"), params).first()
                if row is not None:
                    return _build(SreConfigRecord, row)
                row = conn.execute(text(
                    "UPDATE sre_configs SET sync_state = 'synced', sync_error = NULL, synced_at = :n, "
                    "sync_attempts = sync_attempts + 1, updated_at = :n "
                    "WHERE tenant_id = :t AND kind = :k AND item_id = :i RETURNING *"), params).first()
            else:
                row = conn.execute(text(
                    "UPDATE sre_configs SET sync_state = 'sync_failed', sync_error = :e, "
                    "sync_attempts = sync_attempts + 1, updated_at = :n "
                    "WHERE tenant_id = :t AND kind = :k AND item_id = :i RETURNING *"),
                    {**params, "e": error[:200]}).first()
            return _build(SreConfigRecord, row) if row is not None else None
    # -- documents --------------------------------------------------------------------------------------------
    def _session(self, kind: str) -> Any:
        _check(kind, SRE_RECORD_KINDS)
        return _bookkeeping(self.s) if kind in SRE_BOOKKEEPING_KINDS else self.s.write()
    def record_put(self, kind: str, item_id: str, body: dict[str, Any]) -> SreRecord:
        from dpe_store.postgres import _build
        with self._session(kind) as conn:
            row = conn.execute(text(
                "INSERT INTO sre_records (id, tenant_id, kind, item_id, body, created_at) "
                "VALUES (:id, :t, :k, :i, CAST(:b AS jsonb), :n) ON CONFLICT (tenant_id, kind, item_id) "
                "DO UPDATE SET body = EXCLUDED.body RETURNING *"),
                {"id": _new_id(), "t": self.s.tenant_id, "k": kind, "i": item_id, "b": _json(body), "n": _now()}
            ).one()
            return _build(SreRecord, row)
    def record_get(self, kind: str, item_id: str) -> SreRecord | None:
        _check(kind, SRE_RECORD_KINDS)
        with self.s.read() as conn:
            return self._one(conn, "sre_records", SreRecord, "kind = :k AND item_id = :i", {"k": kind, "i": item_id})
    def record_list(self, kind: str) -> list[SreRecord]:
        _check(kind, SRE_RECORD_KINDS)
        with self.s.read() as conn:
            return self.s.list(conn, "sre_records", SreRecord, "kind = :k", {"k": kind})
    def record_delete(self, kind: str, item_id: str) -> bool:
        with self._session(kind) as conn:
            result = conn.execute(text("DELETE FROM sre_records WHERE tenant_id = :t AND kind = :k AND item_id = :i"),
                                  {"t": self.s.tenant_id, "k": kind, "i": item_id})
            return result.rowcount > 0
    # -- standing approvals -----------------------------------------------------------------------------------
    def approval_create(self, scope: dict[str, Any], risk_ceiling: str, expires_at: datetime, max_uses: int,
                        created_by: str, approval_id: str | None = None) -> StandingApprovalRecord:
        record = StandingApprovalRecord(
            id=_uid(approval_id) or _new_id(), tenant_id=self.s.tenant_id, created_at=_now(), scope=dict(scope),
            risk_ceiling=risk_ceiling, expires_at=expires_at, max_uses=max_uses, created_by=created_by)  # type: ignore[arg-type]
        with self.s.write() as conn:
            conn.execute(text(
                "INSERT INTO standing_approvals (id, tenant_id, scope, risk_ceiling, expires_at, max_uses, uses, "
                "created_by, created_at) VALUES (:id, :t, CAST(:sc AS jsonb), :r, :e, :m, 0, :u, :n)"),
                {"id": record.id, "t": self.s.tenant_id, "sc": _json(record.scope), "r": risk_ceiling,
                 "e": expires_at, "m": max_uses, "u": created_by, "n": record.created_at})
        return record
    def approval_get(self, approval_id: str) -> StandingApprovalRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, "standing_approvals", approval_id, StandingApprovalRecord)
    def approval_list(self) -> list[StandingApprovalRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, "standing_approvals", StandingApprovalRecord)
    def approval_update(self, approval_id: str, **fields: Any) -> StandingApprovalRecord | None:
        if {"id", "tenant_id", "uses"} & set(fields):
            raise StoreError("id, tenant_id and uses cannot be changed")
        with self.s.write() as conn:
            if self.s.get(conn, "standing_approvals", approval_id, StandingApprovalRecord) is None:
                return None
            return self.s.update(conn, "standing_approvals", approval_id, fields, StandingApprovalRecord)
    def approval_delete(self, approval_id: str) -> bool:
        rid = _uid(approval_id)
        if rid is None:
            return False
        with self.s.write() as conn:
            result = conn.execute(text("DELETE FROM standing_approvals WHERE tenant_id = :t AND id = :i"),
                                  {"t": self.s.tenant_id, "i": rid})
            return result.rowcount > 0
    def approval_consume(self, approval_id: str, now: datetime) -> StandingApprovalRecord | None:
        from dpe_store.postgres import _build
        rid = _uid(approval_id)
        if rid is None:
            return None
        with self.s.write() as conn:
            row = conn.execute(text(
                "UPDATE standing_approvals SET uses = uses + 1 WHERE tenant_id = :t AND id = :i "
                "AND expires_at > :now AND uses < max_uses RETURNING *"),
                {"t": self.s.tenant_id, "i": rid, "now": now}).first()
            return _build(StandingApprovalRecord, row) if row is not None else None
    # -- state ------------------------------------------------------------------------------------------------
    @staticmethod
    def _state(row: Any) -> SreState:
        if row is None:
            return SreState()
        shift = row.shift_start
        return SreState(shift_start=shift.astimezone(timezone.utc) if shift is not None else None,
                        alert_volume=row.alert_volume, alert_suppressed=row.alert_suppressed)
    def state_get(self) -> SreState:
        with self.s.read() as conn:
            row = conn.execute(text("SELECT * FROM sre_state WHERE tenant_id = :t"), {"t": self.s.tenant_id}).first()
            return self._state(row)
    def state_set_shift_start(self, value: datetime | None) -> None:
        with _bookkeeping(self.s) as conn:
            conn.execute(text(
                "INSERT INTO sre_state (id, tenant_id, shift_start, alert_volume, alert_suppressed, created_at) "
                "VALUES (:id, :t, :v, 0, 0, :n) ON CONFLICT (tenant_id) DO UPDATE SET shift_start = EXCLUDED.shift_start"),
                {"id": _new_id(), "t": self.s.tenant_id, "v": value, "n": _now()})
    def state_add_alert_counts(self, volume: int, suppressed: int) -> SreState:
        with _bookkeeping(self.s) as conn:
            row = conn.execute(text(
                "INSERT INTO sre_state (id, tenant_id, alert_volume, alert_suppressed, created_at) "
                "VALUES (:id, :t, :v, :s, :n) ON CONFLICT (tenant_id) DO UPDATE SET "
                "alert_volume = sre_state.alert_volume + EXCLUDED.alert_volume, "
                "alert_suppressed = sre_state.alert_suppressed + EXCLUDED.alert_suppressed RETURNING *"),
                {"id": _new_id(), "t": self.s.tenant_id, "v": volume, "s": suppressed, "n": _now()}).one()
            return self._state(row)
