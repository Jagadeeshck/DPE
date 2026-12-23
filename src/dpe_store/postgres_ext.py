"""PostgreSQL repositories added in contract version 1.5.0. Wired into ``PostgresTenantRepository`` by postgres.py.
Foreign key checks bypass row-level security, so every parent row is read through the tenant-bound ``_Scope`` before
an insert. A parent of another tenant therefore looks missing, exactly as in the in-memory implementation.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterator
from uuid import UUID, uuid4
from sqlalchemy import Connection as SAConnection
from sqlalchemy import text
from dpe_store.models import Blueprint, DeploymentRun, Incident, SecretRef
from dpe_store.models_ext import (
    ACCESS_GRANT_STATES,
    ACCESS_GRANT_TRANSITIONS,
    ACCESS_REQUEST_STATES,
    ACCESS_REQUEST_TRANSITIONS,
    AccessApproval,
    AccessGrantRecord,
    AccessNotice,
    AccessRequestRecord,
    ConnectorIntegration,
    ConnectorPluginRecord,
    DataObsRegistration,
    NotificationChannel,
    PlatformResource,
    Remediation,
    TriageEntry,
)
from dpe_store.protocol import ConflictError, InvalidTransitionError, StoreError
if TYPE_CHECKING:  # postgres.py imports this module, so these are only needed for annotations
    from dpe_store.postgres import PostgresRepository, _Scope


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


def _uid(value: str | None) -> str | None:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError):
        return None


def _check_ref(scope: _Scope, ref: SecretRef) -> None:
    if ref.scope != scope.tenant_id:
        raise StoreError("secret reference scope does not match tenant")


def _dump_ref(ref: SecretRef) -> dict[str, Any]:
    return ref.model_dump(mode="json")


class _RemediationRepo:
    T = "remediations"
    OUTCOMES = frozenset({"cleared", "not_cleared"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, incident_id: str, action_id: str, environment_id: str, base_blueprint_version: int,
               summary: str, blueprint_diff: dict[str, Any], impact: str = "", risk: str = "medium"
               ) -> Remediation | None:
        iid = _uid(incident_id)
        if iid is None:
            return None
        rem = Remediation(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), incident_id=iid,
                          action_id=action_id, environment_id=environment_id,
                          base_blueprint_version=base_blueprint_version, summary=summary,
                          blueprint_diff=blueprint_diff, impact=impact, risk=risk)
        with self.s.write() as conn:
            if self.s.get(conn, "incidents", iid, Incident) is None:
                return None
            self.s.insert(conn, self.T, rem.model_dump())
            self.s.audit(conn, "remediation.proposed", "remediation", rem.id,
                         {"incident_id": iid, "action_id": action_id, "risk": risk})
        return rem

    def get(self, remediation_id: str) -> Remediation | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, remediation_id, Remediation)

    def list(self, incident_id: str | None = None) -> list[Remediation]:
        iid = _uid(incident_id) if incident_id is not None else None
        if incident_id is not None and iid is None:
            return []
        with self.s.read() as conn:
            if iid is None:
                return self.s.list(conn, self.T, Remediation)
            return self.s.list(conn, self.T, Remediation, "incident_id = :i", {"i": iid})

    def mark_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None:
        with self.s.write() as conn:
            rem = self.s.get(conn, self.T, remediation_id, Remediation)
            if rem is None:
                return None
            if self.s.get(conn, "deployment_runs", run_id, DeploymentRun) is None or \
                    self.s.get(conn, "blueprints", blueprint_id, Blueprint) is None:
                return None
            if rem.state != "proposed":
                raise InvalidTransitionError(f"{rem.state} -> selected is not allowed")
            updated = self.s.update(conn, self.T, rem.id,
                                    {"state": "selected", "run_id": _uid(run_id), "blueprint_id": _uid(blueprint_id),
                                     "selected_by": self.s.ctx.user_id, "selected_at": _now()}, Remediation)
            self.s.audit(conn, "remediation.selected", "remediation", rem.id,
                         {"incident_id": rem.incident_id, "run_id": updated.run_id})
            return updated

    def claim_selected(self, remediation_id: str) -> Remediation | None:
        """Atomically move ``proposed`` to ``selected``. ``None`` when missing, other tenant or already claimed."""
        rid = _uid(remediation_id)
        if rid is None:
            return None
        with self.s.write() as conn:
            row = conn.execute(
                text(f"UPDATE {self.T} SET state = 'selected', selected_by = :u, selected_at = :n "
                     "WHERE id = :id AND tenant_id = :t AND state = 'proposed' RETURNING *"),
                {"u": self.s.ctx.user_id, "n": _now(), "id": rid, "t": self.s.tenant_id}).first()
            if row is None:
                return None
            from dpe_store.postgres import _build
            rem = _build(Remediation, row)
            self.s.audit(conn, "remediation.claimed", "remediation", rem.id, {"incident_id": rem.incident_id})
            return rem

    def finalize_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None:
        """Attach the plan run and blueprint to a claimed remediation."""
        with self.s.write() as conn:
            rem = self.s.get(conn, self.T, remediation_id, Remediation)
            if rem is None:
                return None
            if self.s.get(conn, "deployment_runs", run_id, DeploymentRun) is None or \
                    self.s.get(conn, "blueprints", blueprint_id, Blueprint) is None:
                return None
            if rem.state != "selected" or rem.run_id is not None:
                raise InvalidTransitionError("only a claimed remediation without a run can be finalized")
            updated = self.s.update(conn, self.T, rem.id, {"run_id": _uid(run_id), "blueprint_id": _uid(blueprint_id)},
                                    Remediation)
            self.s.audit(conn, "remediation.selected", "remediation", rem.id,
                         {"incident_id": rem.incident_id, "run_id": updated.run_id})
            return updated

    def release_claim(self, remediation_id: str) -> Remediation | None:
        """Compensate a claim whose plan run was never created: ``selected`` without a run goes back to ``proposed``."""
        with self.s.write() as conn:
            rem = self.s.get(conn, self.T, remediation_id, Remediation)
            if rem is None:
                return None
            if rem.state != "selected" or rem.run_id is not None:
                raise InvalidTransitionError("only a claim without a run can be released")
            updated = self.s.update(conn, self.T, rem.id,
                                    {"state": "proposed", "selected_by": None, "selected_at": None}, Remediation)
            self.s.audit(conn, "remediation.claim_released", "remediation", rem.id, {"incident_id": rem.incident_id})
            return updated

    def set_outcome(self, remediation_id: str, outcome: str) -> Remediation | None:
        if outcome not in self.OUTCOMES:
            raise ValueError("outcome must be cleared or not_cleared")
        with self.s.write() as conn:
            rem = self.s.get(conn, self.T, remediation_id, Remediation)
            if rem is None:
                return None
            if rem.state != "selected":
                raise InvalidTransitionError("an outcome needs a selected remediation")
            updated = self.s.update(conn, self.T, rem.id, {"outcome": outcome}, Remediation)
            self.s.audit(conn, "remediation.outcome_recorded", "remediation", rem.id, {"outcome": outcome})
            return updated


class _NotificationChannelRepo:
    T = "notification_channels"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, kind: str, name: str, secret_ref: SecretRef, config: dict[str, Any] | None = None,
               events: list[str] | None = None) -> NotificationChannel:
        _check_ref(self.s, secret_ref)
        channel = NotificationChannel(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), kind=kind,
                                      name=name, secret_ref=secret_ref, config=config or {}, events=list(events or []))
        with self.s.write() as conn:
            self.s.insert(conn, self.T, {**channel.model_dump(), "secret_ref": _dump_ref(secret_ref)})
            self.s.audit(conn, "notification_channel.created", "notification_channel", channel.id,
                         {"kind": kind, "name": name})
        return channel

    def get(self, channel_id: str) -> NotificationChannel | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, channel_id, NotificationChannel)

    def list(self) -> list[NotificationChannel]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, NotificationChannel)

    def delete(self, channel_id: str) -> bool:
        with self.s.write() as conn:
            channel = self.s.get(conn, self.T, channel_id, NotificationChannel)
            if channel is None:
                return False
            conn.execute(text(f"DELETE FROM {self.T} WHERE id = :id AND tenant_id = :t"),
                         {"id": channel.id, "t": self.s.tenant_id})
            self.s.audit(conn, "notification_channel.deleted", "notification_channel", channel.id,
                         {"kind": channel.kind})
            return True


class _DataObsRegistrationRepo:
    T = "dataobs_registrations"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, secret_ref: SecretRef) -> DataObsRegistration:
        _check_ref(self.s, secret_ref)
        with self.s.write() as conn:
            rows = self.s.list(conn, self.T, DataObsRegistration)
            if rows:
                reg = self.s.update(conn, self.T, rows[0].id,
                                    {"secret_ref": _dump_ref(secret_ref), "updated_at": _now()}, DataObsRegistration)
            else:
                reg = DataObsRegistration(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                          secret_ref=secret_ref, updated_at=_now())
                self.s.insert(conn, self.T, {**reg.model_dump(), "secret_ref": _dump_ref(secret_ref)})
            self.s.audit(conn, "dataobs_registration.set", "dataobs_registration", reg.id,
                         {"backend": secret_ref.backend})
            return reg

    def get(self) -> DataObsRegistration | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, DataObsRegistration)
            return rows[0] if rows else None


class _PlatformDataObsRegistrations:
    """Cross-tenant lookup by registration id for the webhook, through the platform role (RLS policy
    ``platform_access``). The caller derives the tenant from the returned record."""

    def __init__(self, repo: PostgresRepository) -> None:
        self.r = repo

    def get(self, registration_id: str) -> DataObsRegistration | None:
        from dpe_store.postgres import _build
        rid = _uid(registration_id)
        if rid is None:
            return None
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text("SELECT * FROM dataobs_registrations WHERE id = :id"), {"id": rid}).first()
            return _build(DataObsRegistration, row) if row is not None else None


class _ConnectorIntegrationRepo:
    T = "connector_integrations"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def put(self, platform_id: str, admin_ref: SecretRef, config: dict[str, Any] | None = None
            ) -> ConnectorIntegration:
        _check_ref(self.s, admin_ref)
        with self.s.write() as conn:
            existing = next((r for r in self.s.list(conn, self.T, ConnectorIntegration)
                             if r.platform_id == platform_id), None)
            if existing is not None:
                rec = self.s.update(conn, self.T, existing.id,
                                    {"admin_ref": _dump_ref(admin_ref), "config": config or {},
                                     "updated_at": _now()}, ConnectorIntegration)
            else:
                rec = ConnectorIntegration(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                           platform_id=platform_id, admin_ref=admin_ref, config=config or {},
                                           updated_at=_now())
                self.s.insert(conn, self.T, {**rec.model_dump(), "admin_ref": _dump_ref(admin_ref)})
            self.s.audit(conn, "connector_integration.set", "connector_integration", rec.id,
                         {"platform_id": platform_id})
            return rec

    def get(self, platform_id: str) -> ConnectorIntegration | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, ConnectorIntegration, "platform_id = :p", {"p": platform_id})
            return rows[0] if rows else None

    def list(self) -> list[ConnectorIntegration]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, ConnectorIntegration)


class _AccessRequestRepo:
    T = "access_requests"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, platform_id: str, access_mode: str, scope: dict[str, Any], justification: str, duration: str,
               principal: str | None = None) -> AccessRequestRecord:
        rec = AccessRequestRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), platform_id=platform_id,
                                  access_mode=access_mode, scope=scope, justification=justification,
                                  duration=duration, requested_by=self.s.ctx.user_id, principal=principal)
        with self.s.write() as conn:
            self.s.insert(conn, self.T, rec.model_dump(mode="json") | {"created_at": rec.created_at})
            self.s.audit(conn, "access_request.submitted", "access_request", rec.id,
                         {"platform_id": platform_id, "mode": access_mode})
        return rec

    def get(self, request_id: str) -> AccessRequestRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, request_id, AccessRequestRecord)

    def list(self, state: str | None = None) -> list[AccessRequestRecord]:
        with self.s.read() as conn:
            if state is None:
                return self.s.list(conn, self.T, AccessRequestRecord)
            return self.s.list(conn, self.T, AccessRequestRecord, "state = :s", {"s": state})

    def set_state(self, request_id: str, state: str, *, reason: str | None = None,
                  decided_at: datetime | None = None, grant_id: str | None = None,
                  policy_results: list[dict[str, Any]] | None = None,
                  plan_preview: dict[str, Any] | None = None) -> AccessRequestRecord | None:
        if state not in ACCESS_REQUEST_STATES:
            raise ValueError("unknown access request state")
        with self.s.write() as conn:
            rec = self.s.get(conn, self.T, request_id, AccessRequestRecord)
            if rec is None:
                return None
            if state not in ACCESS_REQUEST_TRANSITIONS[rec.state]:
                raise InvalidTransitionError(f"{rec.state} -> {state} is not allowed")
            changes: dict[str, Any] = {"state": state}
            for key, value in (("reason", reason), ("decided_at", decided_at), ("grant_id", grant_id),
                               ("policy_results", policy_results), ("plan_preview", plan_preview)):
                if value is not None:
                    changes[key] = value
            updated = self.s.update(conn, self.T, rec.id, changes, AccessRequestRecord)
            self.s.audit(conn, "access_request.state_changed", "access_request", rec.id,
                         {"from": rec.state, "state": state})
            return updated

    def add_approval(self, request_id: str, kind: str, decision: str, comment: str = "") -> AccessRequestRecord | None:
        with self.s.write() as conn:
            rec = self.s.get(conn, self.T, request_id, AccessRequestRecord)
            if rec is None:
                return None
            if rec.state != "pending_approval":
                raise InvalidTransitionError("approvals are recorded only while pending_approval")
            if any(a.kind == kind for a in rec.approvals):
                raise ConflictError("an approval of this kind is already recorded")
            approval = AccessApproval(approver=self.s.ctx.user_id, kind=kind, decision=decision, comment=comment,
                                      decided_at=_now())
            approvals = [a.model_dump(mode="json") for a in (*rec.approvals, approval)]
            updated = self.s.update(conn, self.T, rec.id, {"approvals": approvals}, AccessRequestRecord)
            self.s.audit(conn, "access_request.approval_recorded", "access_request", rec.id,
                         {"kind": kind, "decision": decision})
            return updated


class _AccessGrantRepo:
    T = "access_grants"
    FIELDS = frozenset({"next_review_at", "review_deadline", "last_reviewed_at", "revoked_at", "revoke_requested_at"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, request_id: str, platform_id: str, granted_mode: str, granted_scope: dict[str, Any],
               role_name: str, principal: str | None, statements: list[str], expires_at: datetime,
               next_review_at: datetime | None = None, resource_id: str | None = None
               ) -> AccessGrantRecord | None:
        rid = _uid(request_id)
        if rid is None:
            return None
        grant = AccessGrantRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), request_id=rid,
                                  platform_id=platform_id, granted_mode=granted_mode, granted_scope=granted_scope,
                                  role_name=role_name, principal=principal, statements=list(statements),
                                  expires_at=expires_at, next_review_at=next_review_at, resource_id=resource_id)
        with self.s.write() as conn:
            if self.s.get(conn, "access_requests", rid, AccessRequestRecord) is None:
                return None
            if self.s.list(conn, self.T, AccessGrantRecord, "request_id = :r", {"r": rid}):
                raise ConflictError("a grant already exists for this request")
            self.s.insert(conn, self.T, grant.model_dump())
            self.s.audit(conn, "access_grant.created", "access_grant", grant.id,
                         {"request_id": rid, "mode": granted_mode, "role_name": role_name})
        return grant

    def get(self, grant_id: str) -> AccessGrantRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, grant_id, AccessGrantRecord)

    def get_by_request(self, request_id: str) -> AccessGrantRecord | None:
        rid = _uid(request_id)
        if rid is None:
            return None
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, AccessGrantRecord, "request_id = :r", {"r": rid})
            return rows[0] if rows else None

    def list(self, state: str | None = None) -> list[AccessGrantRecord]:
        with self.s.read() as conn:
            if state is None:
                return self.s.list(conn, self.T, AccessGrantRecord)
            return self.s.list(conn, self.T, AccessGrantRecord, "state = :s", {"s": state})

    def set_state(self, grant_id: str, state: str, **fields: Any) -> AccessGrantRecord | None:
        unknown = set(fields) - self.FIELDS
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        if state not in ACCESS_GRANT_STATES:
            raise ValueError("unknown access grant state")
        with self.s.write() as conn:
            grant = self.s.get(conn, self.T, grant_id, AccessGrantRecord)
            if grant is None:
                return None
            if state not in ACCESS_GRANT_TRANSITIONS[grant.state]:
                raise InvalidTransitionError(f"{grant.state} -> {state} is not allowed")
            updated = self.s.update(conn, self.T, grant.id, {"state": state, **fields}, AccessGrantRecord)
            self.s.audit(conn, "access_grant.state_changed", "access_grant", grant.id,
                         {"from": grant.state, "state": state})
            return updated

    def request_revoke(self, grant_id: str) -> AccessGrantRecord | None:
        """Ask the worker to revoke the grant. Idempotent. Only ``active`` and ``review_due`` grants qualify."""
        with self.s.write() as conn:
            grant = self.s.get(conn, self.T, grant_id, AccessGrantRecord)
            if grant is None:
                return None
            if grant.revoke_requested_at is not None:
                return grant
            if grant.state not in ("active", "review_due"):
                raise InvalidTransitionError(f"a {grant.state} grant cannot be revoked")
            updated = self.s.update(conn, self.T, grant.id, {"revoke_requested_at": _now()}, AccessGrantRecord)
            self.s.audit(conn, "access_grant.revoke_requested", "access_grant", grant.id, {"state": grant.state})
            return updated


class _PlatformResourceRepo:
    T = "platform_resources"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def register(self, component_type: str, provider_id: str, external_id: str, name: str,
                 environment_id: str | None = None) -> PlatformResource:
        with self.s.write() as conn:
            rows = self.s.list(conn, self.T, PlatformResource,
                               "state = 'active' AND component_type = :c AND provider_id = :p AND external_id = :e",
                               {"c": component_type, "p": provider_id, "e": external_id})
            if rows:
                return rows[0]
            res = PlatformResource(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                   environment_id=environment_id, component_type=component_type,
                                   provider_id=provider_id, external_id=external_id, name=name)
            self.s.insert(conn, self.T, res.model_dump())
            self.s.audit(conn, "platform_resource.registered", "platform_resource", res.id,
                         {"component_type": component_type, "provider_id": provider_id})
            return res

    def get(self, resource_id: str) -> PlatformResource | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, resource_id, PlatformResource)

    def list(self, component_type: str | None = None) -> list[PlatformResource]:
        with self.s.read() as conn:
            if component_type is None:
                return self.s.list(conn, self.T, PlatformResource)
            return self.s.list(conn, self.T, PlatformResource, "component_type = :c", {"c": component_type})

    def retire(self, resource_id: str) -> PlatformResource | None:
        with self.s.write() as conn:
            res = self.s.get(conn, self.T, resource_id, PlatformResource)
            if res is None or res.state == "retired":
                return res
            updated = self.s.update(conn, self.T, res.id, {"state": "retired", "retired_at": _now()},
                                    PlatformResource)
            self.s.audit(conn, "platform_resource.retired", "platform_resource", res.id,
                         {"component_type": res.component_type})
            return updated


class _ConnectorPluginRepo:
    T = "connector_plugins"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def record(self, plugin_id: str, platform_id: str, version: str, manifest: dict[str, Any],
               signature_valid: bool) -> ConnectorPluginRecord:
        with self.s.write() as conn:
            rows = self.s.list(conn, self.T, ConnectorPluginRecord, "plugin_id = :p AND version = :v",
                               {"p": plugin_id, "v": version})
            if rows:
                return rows[0]
            rec = ConnectorPluginRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                        plugin_id=plugin_id, platform_id=platform_id, version=version,
                                        manifest=manifest, signature_valid=signature_valid)
            self.s.insert(conn, self.T, rec.model_dump())
            self.s.audit(conn, "connector_plugin.installed", "connector_plugin", rec.id,
                         {"plugin_id": plugin_id, "version": version, "platform_id": platform_id})
            return rec

    def get(self, record_id: str) -> ConnectorPluginRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, record_id, ConnectorPluginRecord)

    def list(self) -> list[ConnectorPluginRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, ConnectorPluginRecord)


@contextmanager
def _bookkeeping(scope: _Scope) -> Iterator[SAConnection]:
    """Tenant-bound session without the suspension check, for system bookkeeping that stays writable while the
    tenant is suspended (triage reservations, webhook throttle counters). RLS still applies."""
    with scope.repo._session(scope.repo.app_role, scope.tenant_id) as conn:
        yield conn


class _TriageRepo:
    """Night_Shift bookkeeping: no audit event and no suspension check, like the dpe_obs.sre triage collection."""
    T = "triage_records"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def reserve(self, incident_id: str) -> tuple[TriageEntry, bool] | None:
        """Return ``(entry, True)`` when this call reserved the incident, ``(entry, False)`` when a row exists."""
        from dpe_store.postgres import _build
        iid = _uid(incident_id)
        if iid is None:
            return None
        with _bookkeeping(self.s) as conn:
            if self.s.get(conn, "incidents", iid, Incident) is None:
                return None
            row = conn.execute(
                text(f"INSERT INTO {self.T} (id, tenant_id, incident_id, state, created_at) "
                     "VALUES (:id, :t, :i, 'reserved', :n) ON CONFLICT (tenant_id, incident_id) DO NOTHING "
                     "RETURNING *"), {"id": _new_id(), "t": self.s.tenant_id, "i": iid, "n": _now()}).first()
            if row is not None:
                return _build(TriageEntry, row), True
            existing = self.s.list(conn, self.T, TriageEntry, "incident_id = :i", {"i": iid})
            return existing[0], False

    def complete(self, incident_id: str, cause_kinds: list[str], summary: str, actions: list[str],
                 pending_decisions: list[str]) -> TriageEntry | None:
        iid = _uid(incident_id)
        if iid is None:
            return None
        with _bookkeeping(self.s) as conn:
            rows = self.s.list(conn, self.T, TriageEntry, "incident_id = :i", {"i": iid})
            if not rows:
                return None
            return self.s.update(conn, self.T, rows[0].id,
                                 {"state": "done", "triaged_at": _now(), "cause_kinds": list(cause_kinds),
                                  "summary": summary, "actions": list(actions),
                                  "pending_decisions": list(pending_decisions)}, TriageEntry)

    def release(self, incident_id: str) -> bool:
        """Drop a ``reserved`` entry so the incident can be triaged again. A ``done`` entry is kept."""
        iid = _uid(incident_id)
        if iid is None:
            return False
        with _bookkeeping(self.s) as conn:
            result = conn.execute(
                text(f"DELETE FROM {self.T} WHERE tenant_id = :t AND incident_id = :i AND state = 'reserved'"),
                {"t": self.s.tenant_id, "i": iid})
            return result.rowcount > 0

    def get(self, incident_id: str) -> TriageEntry | None:
        iid = _uid(incident_id)
        if iid is None:
            return None
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, TriageEntry, "incident_id = :i", {"i": iid})
            return rows[0] if rows else None

    def list(self) -> list[TriageEntry]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, TriageEntry)


class _AccessNoticeRepo:
    T = "access_notices"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, user_id: str, request_id: str, kind: str, message: str = "") -> AccessNotice | None:
        rid = _uid(request_id)
        if rid is None:
            return None
        notice = AccessNotice(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), user_id=user_id,
                              request_id=rid, kind=kind, message=message)
        with self.s.write() as conn:
            if self.s.get(conn, "access_requests", rid, AccessRequestRecord) is None:
                return None
            self.s.insert(conn, self.T, notice.model_dump())
        return notice

    def list_for_user(self, user_id: str, unread_only: bool = False) -> list[AccessNotice]:
        where = "user_id = :u" + (" AND read_at IS NULL" if unread_only else "")
        with self.s.read() as conn:
            return self.s.list(conn, self.T, AccessNotice, where, {"u": user_id})

    def mark_read(self, notice_id: str) -> AccessNotice | None:
        with self.s.write() as conn:
            notice = self.s.get(conn, self.T, notice_id, AccessNotice)
            if notice is None:
                return None
            if notice.read_at is not None:
                return notice
            return self.s.update(conn, self.T, notice.id, {"read_at": _now()}, AccessNotice)


class _WebhookThrottleRepo:
    """Counters that bound webhook audit writes. No audit event (it would defeat the purpose) and no suspension
    check, because the webhook must be able to count while the tenant is suspended."""
    T = "webhook_audit_throttle"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def hit(self, registration_id: str, window_start: datetime) -> int | None:
        """Count one event in the window and return the new count. ``None`` when the registration is not ours."""
        rid = _uid(registration_id)
        if rid is None:
            return None
        with _bookkeeping(self.s) as conn:
            if self.s.get(conn, "dataobs_registrations", rid, DataObsRegistration) is None:
                return None
            return conn.execute(
                text(f"INSERT INTO {self.T} (id, tenant_id, registration_id, window_start, count, created_at) "
                     "VALUES (:id, :t, :r, :w, 1, :n) "
                     "ON CONFLICT (tenant_id, registration_id, window_start) "
                     f"DO UPDATE SET count = {self.T}.count + 1 RETURNING count"),
                {"id": _new_id(), "t": self.s.tenant_id, "r": rid, "w": window_start, "n": _now()}).scalar_one()

    def prune(self, before: datetime) -> int:
        """Delete this tenant's windows that started before ``before``. Returns how many were removed."""
        with _bookkeeping(self.s) as conn:
            result = conn.execute(text(f"DELETE FROM {self.T} WHERE tenant_id = :t AND window_start < :b"),
                                  {"t": self.s.tenant_id, "b": before})
            return result.rowcount
