"""Desired-state sync of SLOs, alert rules and anomaly jobs between DPE and Kibana.
The DPE record is the desired state. ``reconcile`` compares the submitted list with the stored records, then applies
creates, updates and deletes to Kibana in that order and records the result per item: ``synced`` on success,
``sync_failed`` with a reason code on failure. A failed item is never dropped or reported as saved without a mark: a
failed delete keeps the record with ``pending_delete``. ``retry`` re-applies items that are ``sync_failed`` (and
``pending`` ones that a crashed request left behind). Reasons are fixed codes, never response bodies or exception
text, so no secret can end up in a record.
"""
from __future__ import annotations
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from pydantic import BaseModel
from dpe.tenancy import TenantContext
from dpe_obs.models import GatewayResult
from dpe_obs.sre.management import AlertRuleSpec, AnomalyJobSpec, SreManager
from dpe_obs.sre.models import Slo
logger = logging.getLogger(__name__)
PENDING_RETRY_AFTER = timedelta(seconds=60)
RETRY_BACKOFF_BASE = timedelta(seconds=30)
RETRY_BACKOFF_MAX = timedelta(minutes=15)
REASONS = {"unsupported_version": "version_unsupported", "degraded": "observability_unavailable"}
@dataclass(frozen=True)
class SyncResult:
    kind: str
    item_id: str
    action: str   # create, update, delete, retry or unchanged
    status: str   # synced, sync_failed or unchanged
    error: str | None = None
def _reason(result: GatewayResult[Any]) -> str | None:
    if result.observability_status == "ok":
        return None
    return REASONS.get(result.observability_status, "observability_unavailable")
class SreSync:
    """``store_for(ctx)`` returns ``tenant_repo.sre`` of the repository."""
    def __init__(self, manager: SreManager, store_for: Callable[[TenantContext], Any],
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._manager, self._store_for, self._clock = manager, store_for, clock
        self._specs: dict[str, type[BaseModel]] = {"slo": Slo, "alert_rule": AlertRuleSpec,
                                                   "anomaly_job": AnomalyJobSpec}
    def _upsert(self, ctx: TenantContext, kind: str, spec: Any) -> GatewayResult[Any]:
        if kind == "slo":
            return self._manager.upsert_slo(ctx, spec)
        if kind == "alert_rule":
            return self._manager.upsert_alert_rule(ctx, spec)
        return self._manager.create_anomaly_job(ctx, spec)
    def _delete(self, ctx: TenantContext, kind: str, item_id: str) -> GatewayResult[Any]:
        if kind == "slo":
            return self._manager.delete_slo(ctx, item_id)
        if kind == "alert_rule":
            return self._manager.delete_alert_rule(ctx, item_id)
        return self._manager.delete_anomaly_job(ctx, item_id)
    def _apply(self, ctx: TenantContext, store: Any, record: Any, action: str) -> SyncResult:
        """One Kibana call for one stored item, then the result is written back. ``PermissionError`` (suspended
        tenant, role) propagates and leaves the item as it was."""
        kind, item_id = record.kind, record.item_id
        try:
            if record.pending_delete:
                outcome = self._delete(ctx, kind, item_id)
            else:
                outcome = self._upsert(ctx, kind, self._specs[kind].model_validate(record.body))
            error = _reason(outcome)
        except PermissionError:
            raise
        except ValueError:
            error = "invalid_definition"
        except Exception as exc:  # noqa: BLE001 - recorded on the item, never raised
            logger.warning("sre sync failed for %s %s (%s)", kind, item_id, type(exc).__name__)
            error = "sync_error"
        store.config_mark(kind, item_id, error)
        return SyncResult(kind, item_id, action, "synced" if error is None else "sync_failed", error)
    def reconcile(self, ctx: TenantContext, kind: str, desired: list[Any]) -> list[SyncResult]:
        """Make Kibana match ``desired`` (a full list). Raises ``PermissionError`` for a suspended tenant."""
        store = self._store_for(ctx)
        stored = {r.item_id: r for r in store.config_list(kind)}
        wanted = {item.id: item.model_dump(mode="json") for item in desired}
        results: list[SyncResult] = []
        creates = [i for i in wanted if i not in stored]
        updates = [i for i in wanted if i in stored and (stored[i].pending_delete or stored[i].body != wanted[i]
                                                          or stored[i].sync_state != "synced")]
        deletes = [i for i in stored if i not in wanted]
        results.extend(SyncResult(kind, i, "unchanged", "unchanged") for i in wanted
                       if i in stored and i not in updates)
        for item_id in creates + updates:
            action = "create" if item_id in creates else "update"
            record = self._guarded(lambda: store.config_put(kind, item_id, wanted[item_id]))
            results.append(self._apply(ctx, store, record, action))
        for item_id in deletes:
            marked = self._guarded(lambda: store.config_mark_delete(kind, item_id))
            if marked is not None:
                results.append(self._apply(ctx, store, marked, "delete"))
        return results
    @staticmethod
    def _guarded(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - only the store's suspension error is translated
            if type(exc).__name__ == "TenantSuspendedError":
                raise PermissionError("suspended tenants are read-only") from None
            raise
    @staticmethod
    def _due(record: Any, now: datetime) -> bool:
        age = now - record.updated_at
        if record.sync_state == "pending":
            return age >= PENDING_RETRY_AFTER
        if record.sync_state != "sync_failed":
            return False
        return age >= min(RETRY_BACKOFF_BASE * 2 ** min(record.sync_attempts, 10), RETRY_BACKOFF_MAX)
    def retry(self, ctx: TenantContext) -> list[SyncResult]:
        """Re-apply this tenant's ``sync_failed`` items (with a backoff that doubles from 30 seconds to 15 minutes)
        and ``pending`` ones that a crashed request left behind (older than a minute)."""
        store = self._store_for(ctx)
        now, results = self._clock(), []
        for kind in self._specs:
            for record in store.config_list(kind):
                if self._due(record, now):
                    results.append(self._apply(ctx, store, record, "retry"))
        return results
