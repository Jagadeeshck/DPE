"""Repository contract 1.5.0: remediations, channels, registrations, integrations, access requests and grants,
platform resources and connector plugins. Runs against the in-memory and PostgreSQL implementations."""
from __future__ import annotations
import json
import secrets
from datetime import datetime, timedelta, timezone
import pytest
from dpe.tenancy import TenantStatus
from dpe_store import ConflictError, InvalidTransitionError, StoreError, TenantSuspendedError
from dpe_store.models import IncidentState, RunAction, SecretRef
from dpe_store.models_ext import ACCESS_GRANT_TRANSITIONS, ACCESS_REQUEST_TRANSITIONS
SCOPE = {"databases": ["SALES"], "schemas": [], "tables": [], "warehouses": []}


def _ref(ctx, name: str | None = None) -> SecretRef:
    return SecretRef(backend="aws-secretsmanager", name=name or f"dpe/{secrets.token_hex(6)}", scope=ctx.tenant_id)


def _later() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=1)


def _audited(t, fn):
    """Run ``fn`` and return its result with the number of audit events it appended."""
    before = len(t.audit.list())
    result = fn()
    return result, len(t.audit.list()) - before


@pytest.fixture
def incident_a(repo, ctx_a):
    return repo.for_tenant(ctx_a).incidents.create("high", "lag", environment_id=None)


@pytest.fixture
def run_a(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    bp = t.blueprints.create_version(env_a.project_id, env_a.id, [{"name": "kafka", "settings": {}}])
    return t.runs.create(bp.id, RunAction.plan), bp


def _remediation(t, incident, env):
    return t.remediations.create(incident.id, "inc:cause", env.id, 1, "Add one node", {"update": {"k": {"n": 1}}},
                                 "cost", "medium")


def test_incident_environment_and_cleared_state(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    incident = t.incidents.create("critical", "disk", source_ref="ext-1", environment_id=env_a.id)
    assert incident.environment_id == env_a.id and t.incidents.get(incident.id).environment_id == env_a.id
    assert t.incidents.create("low", "x").environment_id is None
    acked = t.incidents.set_state(incident.id, IncidentState.acknowledged)
    assert acked.cleared_at is None
    cleared = t.incidents.set_state(incident.id, IncidentState.cleared)
    assert cleared.state == IncidentState.cleared and cleared.cleared_at is not None
    assert [i.id for i in t.incidents.list(IncidentState.cleared)] == [incident.id]
    other = t.incidents.create("low", "y")
    assert t.incidents.set_state(other.id, IncidentState.resolved).cleared_at is not None


def test_remediation_lifecycle_and_audit(repo, ctx_a, env_a, incident_a, run_a):
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem, events = _audited(t, lambda: _remediation(t, incident_a, env_a))
    assert events == 1 and rem.state == "proposed" and rem.outcome is None and rem.run_id is None
    assert rem.blueprint_diff == {"update": {"k": {"n": 1}}} and rem.base_blueprint_version == 1
    assert t.remediations.get(rem.id) == rem
    assert [r.id for r in t.remediations.list(incident_a.id)] == [rem.id]
    assert t.remediations.list("not-a-uuid") == [] and t.remediations.list(run.id) == []
    with pytest.raises(InvalidTransitionError):
        t.remediations.set_outcome(rem.id, "cleared")
    selected, events = _audited(t, lambda: t.remediations.mark_selected(rem.id, run.id, bp.id))
    assert events == 1 and selected.state == "selected" and selected.run_id == run.id
    assert selected.blueprint_id == bp.id and selected.selected_by == ctx_a.user_id and selected.selected_at
    with pytest.raises(InvalidTransitionError):
        t.remediations.mark_selected(rem.id, run.id, bp.id)
    done, events = _audited(t, lambda: t.remediations.set_outcome(rem.id, "not_cleared"))
    assert events == 1 and done.outcome == "not_cleared"
    assert t.remediations.set_outcome(rem.id, "cleared").outcome == "cleared"
    with pytest.raises(ValueError):
        t.remediations.set_outcome(rem.id, "maybe")
    assert t.audit.first_broken_link() is None


def test_remediation_parents_are_tenant_checked(repo, ctx_a, ctx_b, env_a, incident_a, run_a):
    other = repo.for_tenant(ctx_b)
    assert other.remediations.create(incident_a.id, "a", env_a.id, 1, "s", {}) is None
    assert other.remediations.create("not-a-uuid", "a", env_a.id, 1, "s", {}) is None
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    assert t.remediations.mark_selected(rem.id, "not-a-uuid", bp.id) is None
    assert t.remediations.mark_selected(rem.id, run.id, "not-a-uuid") is None
    assert t.remediations.get(rem.id).state == "proposed"


def test_remediation_cross_tenant_looks_missing(repo, ctx_a, ctx_b, env_a, incident_a, run_a):
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    other = repo.for_tenant(ctx_b)
    assert other.remediations.get(rem.id) is None and other.remediations.list() == []
    assert other.remediations.mark_selected(rem.id, run.id, bp.id) is None
    assert other.remediations.set_outcome(rem.id, "cleared") is None
    assert t.remediations.get(rem.id).state == "proposed"


def test_notification_channels(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    ref = _ref(ctx_a)
    channel, events = _audited(t, lambda: t.notification_channels.create(
        "slack", "ops", ref, {"channel": "#ops"}, ["incident.opened"]))
    assert events == 1 and channel.secret_ref == ref and channel.events == ["incident.opened"]
    assert t.notification_channels.get(channel.id) == channel and t.notification_channels.list() == [channel]
    other = repo.for_tenant(ctx_b)
    assert other.notification_channels.get(channel.id) is None and other.notification_channels.list() == []
    assert other.notification_channels.delete(channel.id) is False
    assert t.notification_channels.get(channel.id) == channel
    with pytest.raises(StoreError):
        t.notification_channels.create("slack", "bad", _ref(ctx_b))
    deleted, events = _audited(t, lambda: t.notification_channels.delete(channel.id))
    assert deleted is True and events == 1 and t.notification_channels.get(channel.id) is None
    assert t.notification_channels.delete(channel.id) is False


def test_dataobs_registration_upsert_and_platform_lookup(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    assert t.dataobs_registrations.get() is None
    first, events = _audited(t, lambda: t.dataobs_registrations.set(_ref(ctx_a)))
    assert events == 1
    new_ref = _ref(ctx_a)
    second = t.dataobs_registrations.set(new_ref)
    assert second.id == first.id and second.secret_ref == new_ref and second.created_at == first.created_at
    assert t.dataobs_registrations.get() == second
    found = repo.platform.dataobs_registrations.get(first.id)
    assert found == second and found.tenant_id == ctx_a.tenant_id
    assert repo.platform.dataobs_registrations.get("not-a-uuid") is None
    assert repo.platform.dataobs_registrations.get(ctx_a.tenant_id) is None
    other = repo.for_tenant(ctx_b)
    assert other.dataobs_registrations.get() is None
    with pytest.raises(StoreError):
        other.dataobs_registrations.set(_ref(ctx_a))
    assert other.dataobs_registrations.set(_ref(ctx_b)).id != first.id


def test_connector_integration_upsert_keeps_id(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    first, events = _audited(t, lambda: t.connector_integrations.put("snowflake", _ref(ctx_a), {"data_owner": "u1"}))
    assert events == 1
    second = t.connector_integrations.put("snowflake", _ref(ctx_a), {"data_owner": "u2", "production": True})
    assert second.id == first.id and second.config == {"data_owner": "u2", "production": True}
    assert t.connector_integrations.get("snowflake") == second and t.connector_integrations.get("bigquery") is None
    t.connector_integrations.put("bigquery", _ref(ctx_a))
    assert len(t.connector_integrations.list()) == 2
    other = repo.for_tenant(ctx_b)
    assert other.connector_integrations.get("snowflake") is None and other.connector_integrations.list() == []
    with pytest.raises(StoreError):
        other.connector_integrations.put("snowflake", _ref(ctx_a))


def test_access_request_lifecycle_and_approvals(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    req, events = _audited(t, lambda: t.access_requests.create("snowflake", "read", SCOPE, "report", "P7D", "svc"))
    assert events == 1 and req.state == "submitted" and req.requested_by == ctx_a.user_id and req.approvals == []
    assert t.access_requests.get(req.id) == req
    with pytest.raises(InvalidTransitionError):
        t.access_requests.add_approval(req.id, "tenant_approver", "approved")
    with pytest.raises(InvalidTransitionError):
        t.access_requests.set_state(req.id, "approved")
    preview = {"statements": ["CREATE ROLE IF NOT EXISTS X"]}
    checked, events = _audited(t, lambda: t.access_requests.set_state(
        req.id, "policy_checked", policy_results=[{"rule_id": "R1", "passed": True}], plan_preview=preview))
    assert events == 1 and checked.policy_results == [{"rule_id": "R1", "passed": True}]
    assert checked.plan_preview == preview
    t.access_requests.set_state(req.id, "pending_approval")
    with_one, events = _audited(t, lambda: t.access_requests.add_approval(req.id, "tenant_approver", "approved", "ok"))
    assert events == 1 and len(with_one.approvals) == 1
    approval = with_one.approvals[0]
    assert approval.kind == "tenant_approver" and approval.approver == ctx_a.user_id and approval.comment == "ok"
    with pytest.raises(ConflictError):
        t.access_requests.add_approval(req.id, "tenant_approver", "rejected")
    both = t.access_requests.add_approval(req.id, "data_owner", "approved")
    assert [a.kind for a in both.approvals] == ["tenant_approver", "data_owner"]
    assert t.access_requests.get(req.id) == both
    decided = datetime.now(timezone.utc)
    approved = t.access_requests.set_state(req.id, "approved", decided_at=decided)
    assert approved.decided_at == decided and approved.policy_results == checked.policy_results
    assert approved.plan_preview == preview
    with pytest.raises(InvalidTransitionError):
        t.access_requests.add_approval(req.id, "data_owner", "approved")
    assert t.access_requests.set_state(req.id, "granting").state == "granting"
    assert t.access_requests.set_state(req.id, "failed", reason="connector_error").reason == "connector_error"
    with pytest.raises(InvalidTransitionError):
        t.access_requests.set_state(req.id, "active")
    assert [r.id for r in t.access_requests.list("failed")] == [req.id] and t.access_requests.list("active") == []
    with pytest.raises(ValueError):
        t.access_requests.set_state(req.id, "nonsense")
    assert t.audit.first_broken_link() is None


def test_access_request_transition_table_is_closed():
    every_state = set(ACCESS_REQUEST_TRANSITIONS)
    assert all(targets <= every_state for targets in ACCESS_REQUEST_TRANSITIONS.values())
    assert ACCESS_REQUEST_TRANSITIONS["granting"] == {"active", "failed", "approved"}
    assert not ACCESS_REQUEST_TRANSITIONS["rejected"] and not ACCESS_REQUEST_TRANSITIONS["failed"]
    assert set(ACCESS_GRANT_TRANSITIONS) == {"active", "review_due", "expired", "revoked"}


def test_access_request_cross_tenant_looks_missing(repo, ctx_a, ctx_b):
    req = repo.for_tenant(ctx_a).access_requests.create("snowflake", "write", SCOPE, "", "PT1H")
    other = repo.for_tenant(ctx_b)
    assert other.access_requests.get(req.id) is None and other.access_requests.list() == []
    assert other.access_requests.set_state(req.id, "policy_checked") is None
    assert other.access_requests.add_approval(req.id, "tenant_approver", "approved") is None
    assert repo.for_tenant(ctx_a).access_requests.get(req.id).state == "submitted"


def _active_request(t):
    req = t.access_requests.create("snowflake", "read", SCOPE, "", "P7D")
    for state in ("policy_checked", "pending_approval", "approved", "granting", "active"):
        t.access_requests.set_state(req.id, state)
    return req


def test_access_grant_lifecycle(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    req = _active_request(t)
    expires = _later()
    grant, events = _audited(t, lambda: t.access_grants.create(
        req.id, "snowflake", "read", SCOPE, "DPE_t_r", "svc", ["GRANT USAGE ON DATABASE SALES TO ROLE DPE_t_r"],
        expires, next_review_at=expires))
    assert events == 1 and grant.state == "active" and grant.request_id == req.id and grant.expires_at == expires
    assert grant.statements == ["GRANT USAGE ON DATABASE SALES TO ROLE DPE_t_r"] and grant.granted_scope == SCOPE
    assert t.access_grants.get(grant.id) == grant and t.access_grants.get_by_request(req.id) == grant
    with pytest.raises(ConflictError):
        t.access_grants.create(req.id, "snowflake", "read", SCOPE, "DPE_t_r2", None, [], expires)
    deadline = _later()
    due, events = _audited(t, lambda: t.access_grants.set_state(grant.id, "review_due", review_deadline=deadline))
    assert events == 1 and due.state == "review_due" and due.review_deadline == deadline
    back = t.access_grants.set_state(grant.id, "active", last_reviewed_at=datetime.now(timezone.utc),
                                     next_review_at=_later())
    assert back.state == "active" and back.last_reviewed_at is not None
    revoked_at = datetime.now(timezone.utc)
    revoked = t.access_grants.set_state(grant.id, "revoked", revoked_at=revoked_at)
    assert revoked.revoked_at == revoked_at
    with pytest.raises(InvalidTransitionError):
        t.access_grants.set_state(grant.id, "active")
    with pytest.raises(ValueError):
        t.access_grants.set_state(grant.id, "expired", role_name="x")
    assert [g.id for g in t.access_grants.list("revoked")] == [grant.id] and t.access_grants.list("active") == []
    other = repo.for_tenant(ctx_b)
    assert other.access_grants.get(grant.id) is None and other.access_grants.get_by_request(req.id) is None
    assert other.access_grants.list() == [] and other.access_grants.set_state(grant.id, "expired") is None
    assert other.access_grants.create(req.id, "snowflake", "read", SCOPE, "r", None, [], expires) is None
    assert t.access_grants.get_by_request("not-a-uuid") is None


def test_platform_resources_register_is_idempotent(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    res, events = _audited(t, lambda: t.platform_resources.register("external_platform", "snowflake", "acct-1", "S"))
    assert events == 1 and res.state == "active" and res.managed == "registered" and res.dataobs_ref is None
    again, events = _audited(t, lambda: t.platform_resources.register("external_platform", "snowflake", "acct-1", "S"))
    assert again == res and events == 0
    other_key = t.platform_resources.register("external_platform", "snowflake", "acct-2", "S2")
    assert other_key.id != res.id
    assert [r.id for r in t.platform_resources.list("external_platform")] == [res.id, other_key.id]
    assert t.platform_resources.list("streaming") == []
    retired, events = _audited(t, lambda: t.platform_resources.retire(res.id))
    assert events == 1 and retired.state == "retired" and retired.retired_at is not None
    assert _audited(t, lambda: t.platform_resources.retire(res.id))[1] == 0
    fresh = t.platform_resources.register("external_platform", "snowflake", "acct-1", "S")
    assert fresh.id != res.id and fresh.state == "active"
    other = repo.for_tenant(ctx_b)
    assert other.platform_resources.get(res.id) is None and other.platform_resources.list() == []
    assert other.platform_resources.retire(res.id) is None
    assert other.platform_resources.register("external_platform", "snowflake", "acct-1", "S").id != res.id


def test_connector_plugin_record_is_idempotent_per_version(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    manifest = {"id": "p", "hash": "abc"}
    rec, events = _audited(t, lambda: t.connector_plugins.record("p", "bigquery", "1.0.0", manifest, True))
    assert events == 1 and rec.signature_valid is True and rec.manifest == manifest
    again, events = _audited(t, lambda: t.connector_plugins.record("p", "bigquery", "1.0.0", manifest, True))
    assert again == rec and events == 0
    newer = t.connector_plugins.record("p", "bigquery", "1.1.0", manifest, True)
    assert newer.id != rec.id and [p.id for p in t.connector_plugins.list()] == [rec.id, newer.id]
    other = repo.for_tenant(ctx_b)
    assert other.connector_plugins.get(rec.id) is None and other.connector_plugins.list() == []


def test_suspended_tenant_cannot_write_but_can_read(repo, ctx_a, env_a, incident_a, run_a):
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    channel = t.notification_channels.create("webhook", "w", _ref(ctx_a))
    req = t.access_requests.create("snowflake", "read", SCOPE, "", "P1D")
    resource = t.platform_resources.register("external_platform", "snowflake", "a", "S")
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    writes = [
        lambda: t.remediations.create(incident_a.id, "x", env_a.id, 1, "s", {}),
        lambda: t.remediations.mark_selected(rem.id, run.id, bp.id),
        lambda: t.remediations.set_outcome(rem.id, "cleared"),
        lambda: t.notification_channels.create("webhook", "w2", _ref(ctx_a)),
        lambda: t.notification_channels.delete(channel.id),
        lambda: t.dataobs_registrations.set(_ref(ctx_a)),
        lambda: t.connector_integrations.put("snowflake", _ref(ctx_a)),
        lambda: t.access_requests.create("snowflake", "read", SCOPE, "", "P1D"),
        lambda: t.access_requests.set_state(req.id, "policy_checked"),
        lambda: t.access_requests.add_approval(req.id, "tenant_approver", "approved"),
        lambda: t.access_grants.create(req.id, "snowflake", "read", SCOPE, "r", None, [], _later()),
        lambda: t.platform_resources.register("external_platform", "snowflake", "b", "S"),
        lambda: t.platform_resources.retire(resource.id),
        lambda: t.connector_plugins.record("p", "snowflake", "1", {}, True),
        lambda: t.incidents.set_state(incident_a.id, IncidentState.cleared),
    ]
    for write in writes:
        with pytest.raises(TenantSuspendedError):
            write()
    assert t.remediations.get(rem.id) == rem and t.notification_channels.get(channel.id) == channel
    assert t.access_requests.get(req.id) == req and t.platform_resources.get(resource.id) == resource


def test_audit_events_carry_no_secret_material(repo, ctx_a, env_a, incident_a, run_a):
    t = repo.for_tenant(ctx_a)
    marker = f"marker-{secrets.token_hex(8)}"
    ref = _ref(ctx_a, name=marker)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    t.remediations.mark_selected(rem.id, run.id, bp.id)
    t.remediations.set_outcome(rem.id, "cleared")
    channel = t.notification_channels.create("email", "mail", ref, {"to": "ops@example.invalid"}, ["incident.opened"])
    t.notification_channels.delete(channel.id)
    t.dataobs_registrations.set(ref)
    t.connector_integrations.put("snowflake", ref, {"data_owner": "u1"})
    req = _active_request(t)
    t.access_requests.set_state(req.id, "review_due")
    t.access_requests.set_state(req.id, "revoked")
    grant_req = _active_request(t)
    grant = t.access_grants.create(grant_req.id, "snowflake", "read", SCOPE, "DPE_x", None, ["GRANT"], _later())
    t.access_grants.set_state(grant.id, "expired")
    resource = t.platform_resources.register("external_platform", "snowflake", "acct", "S")
    t.platform_resources.retire(resource.id)
    t.connector_plugins.record("p", "snowflake", "1", {"id": "p"}, True)
    events = t.audit.list()
    assert events
    forbidden_keys = {"secret_ref", "admin_ref", "secret", "password", "token", "key", "value"}
    for event in events:
        assert not forbidden_keys & {k.lower() for k in event.metadata}
        assert marker not in json.dumps(event.model_dump(mode="json"))
    actions = {e.action for e in events}
    assert {"remediation.proposed", "remediation.selected", "remediation.outcome_recorded",
            "notification_channel.created", "notification_channel.deleted", "dataobs_registration.set",
            "connector_integration.set", "access_request.submitted", "access_request.state_changed",
            "access_grant.created", "access_grant.state_changed", "platform_resource.registered",
            "platform_resource.retired", "connector_plugin.installed"} <= actions
    assert t.audit.first_broken_link() is None
