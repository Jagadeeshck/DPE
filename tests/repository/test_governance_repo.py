from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from dpe_store import ConflictError, ImmutableRecordError, StoreError, TenantSuspendedError
from dpe_store.models import ChangeRequestKind, ChangeRequestState, RunAction, SecretRef
from dpe.tenancy import TenantStatus


@pytest.fixture
def cr_a(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    bp = t.blueprints.create_version(env_a.project_id, env_a.id, [])
    plan = t.runs.create(bp.id, RunAction.plan)
    return t.change_requests.create(env_a.id, plan.id, bp.version, {"plan_summary": "x"})


def _ref(ctx) -> SecretRef:
    return SecretRef(backend="env", name="SERVICENOW_TOKEN", scope=ctx.tenant_id)


def test_profiles_upsert_default_and_environment(repo, ctx_a, env_a):
    repos = repo.for_tenant(ctx_a).governance_profiles
    assert repos.get(None) is None and repos.get(env_a.id) is None
    default = repos.set(None, required_approvals=2, require_ticket=True, ticket_system="servicenow")
    again = repos.set(None, allowed_windows=[{"start": "01:00", "end": "03:00"}])
    assert again.id == default.id and again.required_approvals == 2 and again.environment_id is None
    assert again.allowed_windows == [{"start": "01:00", "end": "03:00"}] and again.require_predecessor_applied
    env_profile = repos.set(env_a.id, required_approvals=1, freeze_active=True)
    assert env_profile.environment_id == env_a.id and env_profile.freeze_active
    assert repos.get(env_a.id) == env_profile and repos.get(None) == again
    assert {p.id for p in repos.list()} == {default.id, env_profile.id}
    with pytest.raises(ValueError):
        repos.set(None, bogus=1)
    with pytest.raises(ValueError):
        repos.set(None, required_approvals=-1)


def test_promotion_path_round_trip(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    prod = t.environments.create(env_a.project_id, "prod")
    path = t.promotion_paths.set(env_a.project_id, [env_a.id, prod.id])
    assert t.promotion_paths.get(env_a.project_id) == path
    updated = t.promotion_paths.set(env_a.project_id, [prod.id])
    assert updated.id == path.id and updated.ordered_environment_ids == [prod.id]
    assert t.promotion_paths.set(env_a.project_id, [env_a.id, "not-an-env"]) is None


def test_change_request_round_trip_and_update(repo, ctx_a, env_a, cr_a):
    t = repo.for_tenant(ctx_a)
    assert cr_a.state == ChangeRequestState.open and cr_a.kind == ChangeRequestKind.standard
    assert cr_a.project_id == env_a.project_id and cr_a.requested_by == ctx_a.user_id
    assert t.change_requests.get(cr_a.id) == cr_a
    assert t.change_requests.list(environment_id=env_a.id) == [cr_a]
    assert t.change_requests.list(plan_run_id=cr_a.plan_run_id) == [cr_a]
    assert t.change_requests.list(plan_run_id="nope") == []
    updated = t.change_requests.update(cr_a.id, ticket_ref="CHG0001")
    assert updated.ticket_ref == "CHG0001" and updated.state == ChangeRequestState.open
    with pytest.raises(ValueError):
        t.change_requests.update(cr_a.id, state="applied")
    assert t.change_requests.create(env_a.id, "missing", 1, {}) is None
    assert t.change_requests.create("missing", cr_a.plan_run_id, 1, {}) is None


def test_terminal_change_request_is_immutable(repo, ctx_a, cr_a):
    t = repo.for_tenant(ctx_a)
    closed = t.change_requests.close(cr_a.id, ChangeRequestState.applied, "evidence/1", "abc")
    assert closed.state == ChangeRequestState.applied and closed.evidence_checksum == "abc"
    with pytest.raises(ImmutableRecordError):
        t.change_requests.update(cr_a.id, ticket_ref="CHG2")
    with pytest.raises(ImmutableRecordError):
        t.change_requests.close(cr_a.id, ChangeRequestState.failed, None, None)
    with pytest.raises(ImmutableRecordError):
        t.change_requests.accept_break_glass(cr_a.id, "outage")
    assert t.change_requests.get(cr_a.id) == closed


def test_close_needs_a_terminal_state(repo, ctx_a, cr_a):
    with pytest.raises(ValueError):
        repo.for_tenant(ctx_a).change_requests.close(cr_a.id, ChangeRequestState.open, None, None)


def test_accept_break_glass_is_atomic_with_review_task_and_audit(repo, ctx_a, cr_a):
    t = repo.for_tenant(ctx_a)
    before = len(t.audit.list())
    record, task = t.change_requests.accept_break_glass(cr_a.id, "payments outage")
    assert record.kind == ChangeRequestKind.break_glass and record.reason == "payments outage"
    assert record.break_glass_approved_by == ctx_a.user_id and record.state == ChangeRequestState.open
    assert task.change_request_id == cr_a.id and task.state == "open"
    assert t.review_tasks.list(cr_a.id) == [task] and t.change_requests.get(cr_a.id) == record
    events = t.audit.list()[before:]
    assert [e.action for e in events] == ["break_glass"]
    assert events[0].resource_type == "change_request" and events[0].resource_id == cr_a.id
    with pytest.raises(ValueError):
        t.change_requests.accept_break_glass(cr_a.id, "  ")
    assert t.audit.first_broken_link() is None


def test_review_tasks(repo, ctx_a, cr_a):
    t = repo.for_tenant(ctx_a)
    task = t.review_tasks.create(cr_a.id, assignee="reviewer")
    assert task.assignee == "reviewer" and t.review_tasks.get(task.id) == task
    done = t.review_tasks.set_state(task.id, "done")
    assert done.state == "done" and t.review_tasks.list() == [done]
    assert t.review_tasks.create("missing") is None
    overdue = t.review_tasks.set_state(task.id, "overdue")
    assert overdue.state == "overdue" and overdue.ticket_ref is None
    tagged = t.review_tasks.set_ticket_ref(task.id, "CHG0042")
    assert tagged.ticket_ref == "CHG0042" and tagged.state == "overdue" and t.review_tasks.get(task.id) == tagged
    assert t.review_tasks.set_ticket_ref("missing", "CHG1") is None


def test_freezes(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    start = datetime.now(timezone.utc)
    freeze = t.freezes.create([env_a.id], start, start + timedelta(hours=2), "release freeze")
    assert freeze.environment_ids == [env_a.id] and freeze.end - freeze.start == timedelta(hours=2)
    assert t.freezes.list() == [freeze]
    assert t.freezes.create(["missing"], start, start, "x") is None


def test_integrations_upsert_and_scope(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    first = t.integrations.put("servicenow", {"base_url": "https://example.service-now.test"}, _ref(ctx_a))
    second = t.integrations.put("servicenow", {"base_url": "https://other.service-now.test"}, _ref(ctx_a))
    assert second.id == first.id and second.config["base_url"].startswith("https://other")
    assert t.integrations.get("servicenow") == second and t.integrations.list() == [second]
    assert t.integrations.get("jira") is None
    with pytest.raises(StoreError):
        t.integrations.put("servicenow", {}, _ref(ctx_b))
    assert repo.for_tenant(ctx_b).integrations.list() == []


def test_package_versions_increment_and_ticket_ref(repo, ctx_a, cr_a):
    t = repo.for_tenant(ctx_a)
    p1 = t.packages.create(cr_a.id, {"a": 1}, "c1")
    p2 = t.packages.create(cr_a.id, {"a": 2}, "c2")
    assert (p1.version, p2.version) == (1, 2)
    assert t.packages.latest(cr_a.id) == p2 and t.packages.list(cr_a.id) == [p1, p2] and t.packages.get(p1.id) == p1
    tagged = t.packages.set_ticket_ref(p2.id, "CHG0009")
    assert tagged.ticket_ref == "CHG0009" and t.packages.latest(cr_a.id) == tagged
    assert t.packages.create("missing", {}, "c") is None and t.packages.latest("missing") is None
    # expected_version guards content that embeds its own version
    with pytest.raises(ConflictError):
        t.packages.create(cr_a.id, {"a": 3}, "c3", expected_version=2)
    p3 = t.packages.create(cr_a.id, {"a": 3}, "c3", expected_version=3)
    assert p3.version == 3 and t.packages.list(cr_a.id) == [p1, tagged, p3]


def test_second_evidence_bundle_conflicts(repo, ctx_a, cr_a):
    t = repo.for_tenant(ctx_a)
    assert t.evidence.get_for(cr_a.id) is None
    bundle = t.evidence.create(cr_a.id, {"k": "v"}, "sum")
    assert t.evidence.get_for(cr_a.id) == bundle
    with pytest.raises(ConflictError):
        t.evidence.create(cr_a.id, {"k": "w"}, "sum2")
    assert t.evidence.get_for(cr_a.id) == bundle
    assert t.evidence.create("missing", {}, "s") is None


def test_drift_findings(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    incident = t.incidents.create("high", "drift")
    finding = t.drift_findings.create(env_a.id, {"changed": 2}, incident_id=incident.id)
    assert finding.incident_id == incident.id and finding.summary == {"changed": 2} and finding.run_id is None
    assert t.drift_findings.list(env_a.id) == [finding] and t.drift_findings.list() == [finding]
    assert t.drift_findings.list("missing") == []
    assert t.drift_findings.create("missing", {}) is None
    assert t.drift_findings.create(env_a.id, {}, incident_id="missing") is None


def test_cross_tenant_access_looks_missing(repo, ctx_a, ctx_b, env_a, cr_a):
    a, b = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
    task = a.review_tasks.create(cr_a.id)
    package = a.packages.create(cr_a.id, {}, "c")
    a.evidence.create(cr_a.id, {}, "c")
    a.drift_findings.create(env_a.id, {})
    a.governance_profiles.set(env_a.id, required_approvals=1)
    a.freezes.create([env_a.id], datetime.now(timezone.utc), datetime.now(timezone.utc), "x")
    a.integrations.put("servicenow", {}, _ref(ctx_a))
    a.promotion_paths.set(env_a.project_id, [env_a.id])
    assert b.change_requests.get(cr_a.id) is None
    assert b.change_requests.update(cr_a.id, ticket_ref="X") is None
    assert b.change_requests.close(cr_a.id, ChangeRequestState.applied, None, None) is None
    assert b.change_requests.accept_break_glass(cr_a.id, "why") is None
    assert a.change_requests.get(cr_a.id).state == ChangeRequestState.open
    assert b.review_tasks.get(task.id) is None and b.review_tasks.set_state(task.id, "done") is None
    assert b.review_tasks.set_ticket_ref(task.id, "CHG1") is None
    assert b.review_tasks.create(cr_a.id) is None
    assert b.packages.get(package.id) is None and b.packages.set_ticket_ref(package.id, "T") is None
    assert b.packages.create(cr_a.id, {}, "c") is None and b.packages.latest(cr_a.id) is None
    assert b.evidence.get_for(cr_a.id) is None and b.evidence.create(cr_a.id, {}, "c") is None
    assert b.drift_findings.create(env_a.id, {}) is None and b.drift_findings.list(env_a.id) == []
    assert b.governance_profiles.set(env_a.id, required_approvals=3) is None
    assert b.governance_profiles.get(env_a.id) is None and b.governance_profiles.list() == []
    assert b.promotion_paths.set(env_a.project_id, [env_a.id]) is None
    assert b.promotion_paths.get(env_a.project_id) is None
    assert b.freezes.create([env_a.id], datetime.now(timezone.utc), datetime.now(timezone.utc), "x") is None
    assert b.freezes.list() == [] and b.integrations.list() == [] and b.integrations.get("servicenow") is None
    assert b.change_requests.list() == [] and b.review_tasks.list() == [] and b.drift_findings.list() == []
    assert b.change_requests.create(env_a.id, cr_a.plan_run_id, 1, {}) is None


def test_suspended_tenant_cannot_write(repo, ctx_a, env_a, cr_a):
    t = repo.for_tenant(ctx_a)
    task = t.review_tasks.create(cr_a.id)
    package = t.packages.create(cr_a.id, {}, "c")
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    now = datetime.now(timezone.utc)
    writes = [
        lambda: t.governance_profiles.set(None, required_approvals=1),
        lambda: t.promotion_paths.set(env_a.project_id, [env_a.id]),
        lambda: t.change_requests.create(env_a.id, cr_a.plan_run_id, 1, {}),
        lambda: t.change_requests.update(cr_a.id, ticket_ref="X"),
        lambda: t.change_requests.accept_break_glass(cr_a.id, "why"),
        lambda: t.change_requests.close(cr_a.id, ChangeRequestState.cancelled, None, None),
        lambda: t.review_tasks.create(cr_a.id),
        lambda: t.review_tasks.set_state(task.id, "done"),
        lambda: t.freezes.create([env_a.id], now, now, "x"),
        lambda: t.integrations.put("servicenow", {}, _ref(ctx_a)),
        lambda: t.packages.create(cr_a.id, {}, "c"),
        lambda: t.packages.set_ticket_ref(package.id, "T"),
        lambda: t.evidence.create(cr_a.id, {}, "c"),
        lambda: t.drift_findings.create(env_a.id, {}),
    ]
    for write in writes:
        with pytest.raises(TenantSuspendedError):
            write()
    assert t.change_requests.get(cr_a.id).state == ChangeRequestState.open
