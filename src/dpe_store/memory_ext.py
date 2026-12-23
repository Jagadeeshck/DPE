"""In-memory repositories added in contract version 1.5.0. Wired into ``InMemoryTenantRepository`` by memory.py."""
from __future__ import annotations
import copy
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4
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
    WebhookThrottleWindow,
)
from dpe_store.protocol import ConflictError, InvalidTransitionError, StoreError
if TYPE_CHECKING:  # memory.py imports this module, so the scope type is only needed for annotations
    from dpe_store.memory import _Data, _Scope


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


def _check_ref(scope: _Scope, ref: SecretRef) -> None:
    if ref.scope != scope.tenant_id:
        raise StoreError("secret reference scope does not match tenant")


class _RemediationRepo:
    TABLE = "remediations"
    OUTCOMES = frozenset({"cleared", "not_cleared"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, incident_id: str, action_id: str, environment_id: str, base_blueprint_version: int,
               summary: str, blueprint_diff: dict[str, Any], impact: str = "", risk: str = "medium"
               ) -> Remediation | None:
        def op() -> Remediation | None:
            if self.s.get("incidents", incident_id, Incident) is None:
                return None
            rem = Remediation(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), incident_id=incident_id,
                              action_id=action_id, environment_id=environment_id,
                              base_blueprint_version=base_blueprint_version, summary=summary,
                              blueprint_diff=copy.deepcopy(blueprint_diff), impact=impact, risk=risk)
            self.s.put(self.TABLE, rem)
            self.s.audit("remediation.proposed", "remediation", rem.id,
                         {"incident_id": incident_id, "action_id": action_id, "risk": risk})
            return rem
        return self.s.mutate(op)

    def get(self, remediation_id: str) -> Remediation | None:
        return self.s.get(self.TABLE, remediation_id, Remediation)

    def list(self, incident_id: str | None = None) -> list[Remediation]:
        return self.s.list(self.TABLE, Remediation, lambda r: incident_id is None or r.incident_id == incident_id)

    def mark_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None:
        def op() -> Remediation | None:
            rem = self.get(remediation_id)
            if rem is None:
                return None
            if self.s.get("runs", run_id, DeploymentRun) is None or \
                    self.s.get("blueprints", blueprint_id, Blueprint) is None:
                return None
            if rem.state != "proposed":
                raise InvalidTransitionError(f"{rem.state} -> selected is not allowed")
            updated = rem.model_copy(update={"state": "selected", "run_id": run_id, "blueprint_id": blueprint_id,
                                             "selected_by": self.s.ctx.user_id, "selected_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("remediation.selected", "remediation", remediation_id,
                         {"incident_id": rem.incident_id, "run_id": run_id})
            return updated
        return self.s.mutate(op)

    def claim_selected(self, remediation_id: str) -> Remediation | None:
        """Atomically move ``proposed`` to ``selected``. ``None`` when missing, other tenant or already claimed."""
        def op() -> Remediation | None:
            rem = self.get(remediation_id)
            if rem is None or rem.state != "proposed":
                return None
            updated = rem.model_copy(update={"state": "selected", "selected_by": self.s.ctx.user_id,
                                             "selected_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("remediation.claimed", "remediation", remediation_id, {"incident_id": rem.incident_id})
            return updated
        return self.s.mutate(op)

    def finalize_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None:
        """Attach the plan run and blueprint to a claimed remediation."""
        def op() -> Remediation | None:
            rem = self.get(remediation_id)
            if rem is None:
                return None
            if self.s.get("runs", run_id, DeploymentRun) is None or \
                    self.s.get("blueprints", blueprint_id, Blueprint) is None:
                return None
            if rem.state != "selected" or rem.run_id is not None:
                raise InvalidTransitionError("only a claimed remediation without a run can be finalized")
            updated = rem.model_copy(update={"run_id": run_id, "blueprint_id": blueprint_id})
            self.s.put(self.TABLE, updated)
            self.s.audit("remediation.selected", "remediation", remediation_id,
                         {"incident_id": rem.incident_id, "run_id": run_id})
            return updated
        return self.s.mutate(op)

    def release_claim(self, remediation_id: str) -> Remediation | None:
        """Compensate a claim whose plan run was never created: ``selected`` without a run goes back to ``proposed``."""
        def op() -> Remediation | None:
            rem = self.get(remediation_id)
            if rem is None:
                return None
            if rem.state != "selected" or rem.run_id is not None:
                raise InvalidTransitionError("only a claim without a run can be released")
            updated = rem.model_copy(update={"state": "proposed", "selected_by": None, "selected_at": None})
            self.s.put(self.TABLE, updated)
            self.s.audit("remediation.claim_released", "remediation", remediation_id,
                         {"incident_id": rem.incident_id})
            return updated
        return self.s.mutate(op)

    def set_outcome(self, remediation_id: str, outcome: str) -> Remediation | None:
        if outcome not in self.OUTCOMES:
            raise ValueError("outcome must be cleared or not_cleared")

        def op() -> Remediation | None:
            rem = self.get(remediation_id)
            if rem is None:
                return None
            if rem.state != "selected":
                raise InvalidTransitionError("an outcome needs a selected remediation")
            updated = rem.model_copy(update={"outcome": outcome})
            self.s.put(self.TABLE, updated)
            self.s.audit("remediation.outcome_recorded", "remediation", remediation_id, {"outcome": outcome})
            return updated
        return self.s.mutate(op)


class _NotificationChannelRepo:
    TABLE = "notification_channels"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, kind: str, name: str, secret_ref: SecretRef, config: dict[str, Any] | None = None,
               events: list[str] | None = None) -> NotificationChannel:
        _check_ref(self.s, secret_ref)

        def op() -> NotificationChannel:
            channel = NotificationChannel(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                          kind=kind, name=name, secret_ref=secret_ref,
                                          config=copy.deepcopy(config or {}), events=list(events or []))
            self.s.put(self.TABLE, channel)
            self.s.audit("notification_channel.created", "notification_channel", channel.id,
                         {"kind": kind, "name": name})
            return channel
        return self.s.mutate(op)

    def get(self, channel_id: str) -> NotificationChannel | None:
        return self.s.get(self.TABLE, channel_id, NotificationChannel)

    def list(self) -> list[NotificationChannel]:
        return self.s.list(self.TABLE, NotificationChannel)

    def delete(self, channel_id: str) -> bool:
        def op() -> bool:
            channel = self.get(channel_id)
            if channel is None:
                return False
            del self.s.data.table(self.TABLE)[channel_id]
            self.s.audit("notification_channel.deleted", "notification_channel", channel_id, {"kind": channel.kind})
            return True
        return self.s.mutate(op)


class _DataObsRegistrationRepo:
    TABLE = "dataobs_registrations"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, secret_ref: SecretRef) -> DataObsRegistration:
        _check_ref(self.s, secret_ref)

        def op() -> DataObsRegistration:
            existing = self.get()
            reg = DataObsRegistration(id=existing.id if existing else _new_id(), tenant_id=self.s.tenant_id,
                                      created_at=existing.created_at if existing else _now(),
                                      secret_ref=secret_ref, updated_at=_now())
            self.s.put(self.TABLE, reg)
            self.s.audit("dataobs_registration.set", "dataobs_registration", reg.id, {"backend": secret_ref.backend})
            return reg
        return self.s.mutate(op)

    def get(self) -> DataObsRegistration | None:
        rows = self.s.list(self.TABLE, DataObsRegistration)
        return rows[0] if rows else None


class _PlatformDataObsRegistrations:
    """Cross-tenant lookup by registration id for the webhook. Platform-level: callers derive the tenant from it."""

    def __init__(self, data: _Data) -> None:
        self.d = data

    def get(self, registration_id: str) -> DataObsRegistration | None:
        with self.d.lock:
            record = self.d.table(_DataObsRegistrationRepo.TABLE).get(registration_id)
        return record if isinstance(record, DataObsRegistration) else None


class _ConnectorIntegrationRepo:
    TABLE = "connector_integrations"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def put(self, platform_id: str, admin_ref: SecretRef, config: dict[str, Any] | None = None
            ) -> ConnectorIntegration:
        _check_ref(self.s, admin_ref)

        def op() -> ConnectorIntegration:
            existing = self.get(platform_id)
            rec = ConnectorIntegration(id=existing.id if existing else _new_id(), tenant_id=self.s.tenant_id,
                                       created_at=existing.created_at if existing else _now(),
                                       platform_id=platform_id, admin_ref=admin_ref,
                                       config=copy.deepcopy(config or {}), updated_at=_now())
            self.s.put(self.TABLE, rec)
            self.s.audit("connector_integration.set", "connector_integration", rec.id, {"platform_id": platform_id})
            return rec
        return self.s.mutate(op)

    def get(self, platform_id: str) -> ConnectorIntegration | None:
        return next((r for r in self.list() if r.platform_id == platform_id), None)

    def list(self) -> list[ConnectorIntegration]:
        return self.s.list(self.TABLE, ConnectorIntegration)


class _AccessRequestRepo:
    TABLE = "access_requests"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, platform_id: str, access_mode: str, scope: dict[str, Any], justification: str, duration: str,
               principal: str | None = None) -> AccessRequestRecord:
        def op() -> AccessRequestRecord:
            rec = AccessRequestRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                      platform_id=platform_id, access_mode=access_mode,
                                      scope=copy.deepcopy(scope), justification=justification, duration=duration,
                                      requested_by=self.s.ctx.user_id, principal=principal)
            self.s.put(self.TABLE, rec)
            self.s.audit("access_request.submitted", "access_request", rec.id,
                         {"platform_id": platform_id, "mode": access_mode})
            return rec
        return self.s.mutate(op)

    def get(self, request_id: str) -> AccessRequestRecord | None:
        return self.s.get(self.TABLE, request_id, AccessRequestRecord)

    def list(self, state: str | None = None) -> list[AccessRequestRecord]:
        return self.s.list(self.TABLE, AccessRequestRecord, lambda r: state is None or r.state == state)

    def set_state(self, request_id: str, state: str, *, reason: str | None = None,
                  decided_at: datetime | None = None, grant_id: str | None = None,
                  policy_results: list[dict[str, Any]] | None = None,
                  plan_preview: dict[str, Any] | None = None) -> AccessRequestRecord | None:
        if state not in ACCESS_REQUEST_STATES:
            raise ValueError("unknown access request state")

        def op() -> AccessRequestRecord | None:
            rec = self.get(request_id)
            if rec is None:
                return None
            if state not in ACCESS_REQUEST_TRANSITIONS[rec.state]:
                raise InvalidTransitionError(f"{rec.state} -> {state} is not allowed")
            changes: dict[str, Any] = {"state": state}
            for key, value in (("reason", reason), ("decided_at", decided_at), ("grant_id", grant_id),
                               ("policy_results", policy_results), ("plan_preview", plan_preview)):
                if value is not None:
                    changes[key] = copy.deepcopy(value)
            updated = rec.model_copy(update=changes)
            self.s.put(self.TABLE, updated)
            self.s.audit("access_request.state_changed", "access_request", request_id,
                         {"from": rec.state, "state": state})
            return updated
        return self.s.mutate(op)

    def add_approval(self, request_id: str, kind: str, decision: str, comment: str = "") -> AccessRequestRecord | None:
        def op() -> AccessRequestRecord | None:
            rec = self.get(request_id)
            if rec is None:
                return None
            if rec.state != "pending_approval":
                raise InvalidTransitionError("approvals are recorded only while pending_approval")
            if any(a.kind == kind for a in rec.approvals):
                raise ConflictError("an approval of this kind is already recorded")
            approval = AccessApproval(approver=self.s.ctx.user_id, kind=kind,
                                      decision=decision, comment=comment, decided_at=_now())
            updated = rec.model_copy(update={"approvals": [*rec.approvals, approval]})
            self.s.put(self.TABLE, updated)
            self.s.audit("access_request.approval_recorded", "access_request", request_id,
                         {"kind": kind, "decision": decision})
            return updated
        return self.s.mutate(op)


class _AccessGrantRepo:
    TABLE = "access_grants"
    FIELDS = frozenset({"next_review_at", "review_deadline", "last_reviewed_at", "revoked_at", "revoke_requested_at"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, request_id: str, platform_id: str, granted_mode: str, granted_scope: dict[str, Any],
               role_name: str, principal: str | None, statements: list[str], expires_at: datetime,
               next_review_at: datetime | None = None, resource_id: str | None = None
               ) -> AccessGrantRecord | None:
        def op() -> AccessGrantRecord | None:
            if self.s.get("access_requests", request_id, AccessRequestRecord) is None:
                return None
            if self.get_by_request(request_id) is not None:
                raise ConflictError("a grant already exists for this request")
            grant = AccessGrantRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                      request_id=request_id, platform_id=platform_id,
                                      granted_mode=granted_mode, granted_scope=copy.deepcopy(granted_scope),
                                      role_name=role_name, principal=principal, statements=list(statements),
                                      expires_at=expires_at, next_review_at=next_review_at, resource_id=resource_id)
            self.s.put(self.TABLE, grant)
            self.s.audit("access_grant.created", "access_grant", grant.id,
                         {"request_id": request_id, "mode": granted_mode, "role_name": role_name})
            return grant
        return self.s.mutate(op)

    def get(self, grant_id: str) -> AccessGrantRecord | None:
        return self.s.get(self.TABLE, grant_id, AccessGrantRecord)

    def get_by_request(self, request_id: str) -> AccessGrantRecord | None:
        return next((g for g in self.list() if g.request_id == request_id), None)

    def list(self, state: str | None = None) -> list[AccessGrantRecord]:
        return self.s.list(self.TABLE, AccessGrantRecord, lambda g: state is None or g.state == state)

    def set_state(self, grant_id: str, state: str, **fields: Any) -> AccessGrantRecord | None:
        unknown = set(fields) - self.FIELDS
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        if state not in ACCESS_GRANT_STATES:
            raise ValueError("unknown access grant state")

        def op() -> AccessGrantRecord | None:
            grant = self.get(grant_id)
            if grant is None:
                return None
            if state not in ACCESS_GRANT_TRANSITIONS[grant.state]:
                raise InvalidTransitionError(f"{grant.state} -> {state} is not allowed")
            updated = grant.model_copy(update={"state": state, **fields})
            self.s.put(self.TABLE, updated)
            self.s.audit("access_grant.state_changed", "access_grant", grant_id, {"from": grant.state, "state": state})
            return updated
        return self.s.mutate(op)

    def request_revoke(self, grant_id: str) -> AccessGrantRecord | None:
        """Ask the worker to revoke the grant. Idempotent. Only ``active`` and ``review_due`` grants qualify."""
        def op() -> AccessGrantRecord | None:
            grant = self.get(grant_id)
            if grant is None:
                return None
            if grant.revoke_requested_at is not None:
                return grant
            if grant.state not in ("active", "review_due"):
                raise InvalidTransitionError(f"a {grant.state} grant cannot be revoked")
            updated = grant.model_copy(update={"revoke_requested_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("access_grant.revoke_requested", "access_grant", grant_id, {"state": grant.state})
            return updated
        return self.s.mutate(op)


class _PlatformResourceRepo:
    TABLE = "platform_resources"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def register(self, component_type: str, provider_id: str, external_id: str, name: str,
                 environment_id: str | None = None) -> PlatformResource:
        def op() -> PlatformResource:
            existing = next((r for r in self.list(component_type)
                             if r.state == "active" and r.provider_id == provider_id and r.external_id == external_id),
                            None)
            if existing is not None:
                return existing
            res = PlatformResource(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                   environment_id=environment_id, component_type=component_type,
                                   provider_id=provider_id, external_id=external_id, name=name)
            self.s.put(self.TABLE, res)
            self.s.audit("platform_resource.registered", "platform_resource", res.id,
                         {"component_type": component_type, "provider_id": provider_id})
            return res
        return self.s.mutate(op)

    def get(self, resource_id: str) -> PlatformResource | None:
        return self.s.get(self.TABLE, resource_id, PlatformResource)

    def list(self, component_type: str | None = None) -> list[PlatformResource]:
        return self.s.list(self.TABLE, PlatformResource,
                           lambda r: component_type is None or r.component_type == component_type)

    def retire(self, resource_id: str) -> PlatformResource | None:
        def op() -> PlatformResource | None:
            res = self.get(resource_id)
            if res is None or res.state == "retired":
                return res
            updated = res.model_copy(update={"state": "retired", "retired_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("platform_resource.retired", "platform_resource", resource_id,
                         {"component_type": res.component_type})
            return updated
        return self.s.mutate(op)


class _ConnectorPluginRepo:
    TABLE = "connector_plugins"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def record(self, plugin_id: str, platform_id: str, version: str, manifest: dict[str, Any],
               signature_valid: bool) -> ConnectorPluginRecord:
        def op() -> ConnectorPluginRecord:
            existing = next((p for p in self.list() if p.plugin_id == plugin_id and p.version == version), None)
            if existing is not None:
                return existing
            rec = ConnectorPluginRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                        plugin_id=plugin_id, platform_id=platform_id, version=version,
                                        manifest=copy.deepcopy(manifest), signature_valid=signature_valid)
            self.s.put(self.TABLE, rec)
            self.s.audit("connector_plugin.installed", "connector_plugin", rec.id,
                         {"plugin_id": plugin_id, "version": version, "platform_id": platform_id})
            return rec
        return self.s.mutate(op)

    def get(self, record_id: str) -> ConnectorPluginRecord | None:
        return self.s.get(self.TABLE, record_id, ConnectorPluginRecord)

    def list(self) -> list[ConnectorPluginRecord]:
        return self.s.list(self.TABLE, ConnectorPluginRecord)


class _TriageRepo:
    """Night_Shift bookkeeping: no audit event and no suspension check, like the dpe_obs.sre triage collection."""
    TABLE = "triage_records"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def reserve(self, incident_id: str) -> tuple[TriageEntry, bool] | None:
        """Return ``(entry, True)`` when this call reserved the incident, ``(entry, False)`` when a row exists."""
        with self.s.data.lock:
            if self.s.get("incidents", incident_id, Incident) is None:
                return None
            existing = self.get(incident_id)
            if existing is not None:
                return existing, False
            entry = TriageEntry(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), incident_id=incident_id)
            self.s.put(self.TABLE, entry)
            return entry, True

    def complete(self, incident_id: str, cause_kinds: list[str], summary: str, actions: list[str],
                 pending_decisions: list[str]) -> TriageEntry | None:
        with self.s.data.lock:
            entry = self.get(incident_id)
            if entry is None:
                return None
            updated = entry.model_copy(update={"state": "done", "triaged_at": _now(), "cause_kinds": list(cause_kinds),
                                               "summary": summary, "actions": list(actions),
                                               "pending_decisions": list(pending_decisions)})
            self.s.put(self.TABLE, updated)
            return updated

    def release(self, incident_id: str) -> bool:
        """Drop a ``reserved`` entry so the incident can be triaged again. A ``done`` entry is kept."""
        with self.s.data.lock:
            entry = self.get(incident_id)
            if entry is None or entry.state != "reserved":
                return False
            del self.s.data.table(self.TABLE)[entry.id]
            return True

    def get(self, incident_id: str) -> TriageEntry | None:
        return next((e for e in self.list() if e.incident_id == incident_id), None)

    def list(self) -> list[TriageEntry]:
        return self.s.list(self.TABLE, TriageEntry)


class _AccessNoticeRepo:
    TABLE = "access_notices"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, user_id: str, request_id: str, kind: str, message: str = "") -> AccessNotice | None:
        def op() -> AccessNotice | None:
            if self.s.get("access_requests", request_id, AccessRequestRecord) is None:
                return None
            notice = AccessNotice(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), user_id=user_id,
                                  request_id=request_id, kind=kind, message=message)
            self.s.put(self.TABLE, notice)
            return notice
        return self.s.mutate(op)

    def list_for_user(self, user_id: str, unread_only: bool = False) -> list[AccessNotice]:
        return self.s.list(self.TABLE, AccessNotice,
                           lambda n: n.user_id == user_id and (not unread_only or n.read_at is None))

    def mark_read(self, notice_id: str) -> AccessNotice | None:
        def op() -> AccessNotice | None:
            notice = self.s.get(self.TABLE, notice_id, AccessNotice)
            if notice is None:
                return None
            if notice.read_at is not None:
                return notice
            updated = notice.model_copy(update={"read_at": _now()})
            self.s.put(self.TABLE, updated)
            return updated
        return self.s.mutate(op)


class _WebhookThrottleRepo:
    """Counters that bound webhook audit writes. No audit event (it would defeat the purpose) and no suspension
    check, because the webhook must be able to count while the tenant is suspended."""
    TABLE = "webhook_audit_throttle"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def hit(self, registration_id: str, window_start: datetime) -> int | None:
        """Count one event in the window and return the new count. ``None`` when the registration is not ours."""
        with self.s.data.lock:
            reg = self.s.get("dataobs_registrations", registration_id, DataObsRegistration)
            if reg is None:
                return None
            row = next((r for r in self.s.list(self.TABLE, WebhookThrottleWindow)
                        if r.registration_id == reg.id and r.window_start == window_start), None)
            if row is None:
                row = WebhookThrottleWindow(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                            registration_id=reg.id, window_start=window_start, count=0)
            updated = row.model_copy(update={"count": row.count + 1})
            self.s.put(self.TABLE, updated)
            return updated.count

    def prune(self, before: datetime) -> int:
        """Delete this tenant's windows that started before ``before``. Returns how many were removed."""
        with self.s.data.lock:
            old = [r for r in self.s.list(self.TABLE, WebhookThrottleWindow) if r.window_start < before]
            for row in old:
                del self.s.data.table(self.TABLE)[row.id]
            return len(old)
