"""Break-glass: Property 27 through the service, plus the route behaviour."""
from __future__ import annotations
import re
from fastapi import HTTPException
from hypothesis import given, settings
from hypothesis import strategies as st
from gov_helpers import apply, approve, create_cr, ctx_for, plan_env, setup_project
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_api.governance.deps import GovernanceServices
from dpe_api.governance.service import GovernanceService
from dpe_api.tenant_state import TenantState
from dpe_store import InMemoryRepository
from dpe_store.models import ChangeRequestKind, ChangeRequestState, EnvironmentType, RunAction
class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
    def notify(self, event: str, payload: dict) -> None:
        self.events.append((event, payload))
reasons = st.one_of(st.sampled_from(["", " ", "\t\n "]),
                    st.text(min_size=1, max_size=20, alphabet=st.characters(categories=["L", "N"])))
def _fresh(role: Role):
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t")
    admin = repo.for_tenant(TenantContext(tenant.id, "admin-user", Role.admin))
    project = admin.projects.create("p")
    env = admin.environments.create(project.id, "e", EnvironmentType.production)
    blueprint = admin.blueprints.create_version(project.id, env.id, [], {})
    plan = admin.runs.create(blueprint.id, RunAction.plan)
    record = admin.change_requests.create(env.id, plan.id, blueprint.version, {})
    ctx = TenantContext(tenant.id, f"{role.value}-user", role)
    notifier = RecordingNotifier()
    service = GovernanceService(repo, repo.for_tenant(ctx), ctx, TenantState(), GovernanceServices(notifier=notifier),
                                Redactor())
    return admin, service, record, notifier
# Feature: dpe-multitenant-platform, Property 27: Break-glass requires admin approval and a reason
@settings(max_examples=150, deadline=None)
@given(role=st.sampled_from(list(Role)), reason=reasons)
def test_service_accepts_break_glass_only_for_admin_with_a_reason(role, reason) -> None:
    admin, service, record, notifier = _fresh(role)
    acceptable = role == Role.admin and re.sub(r"\s", "", reason) != ""
    if acceptable:
        updated, task = service.request_break_glass(record.id, reason)
        assert updated.kind == ChangeRequestKind.break_glass and updated.break_glass_approved_by == "admin-user"
        assert [t.id for t in admin.review_tasks.list(record.id)] == [task.id]
        assert [e.action for e in admin.audit.list("change_request", record.id)].count("break_glass") == 1
        assert [e for e, _ in notifier.events] == ["break_glass"]
    else:
        try:
            service.request_break_glass(record.id, reason)
        except HTTPException as exc:
            assert exc.status_code == (403 if role != Role.admin else 422)
        else:
            raise AssertionError("break-glass was accepted")
        assert admin.change_requests.get(record.id).kind == ChangeRequestKind.standard
        assert admin.review_tasks.list(record.id) == []
        assert "break_glass" not in [e.action for e in admin.audit.list()]
def _cr(world):
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    return env, run, create_cr(world, env, run).json()
def _break_glass(world, cr_id: str, role: str = "admin", tenant: str = "a", **body):
    return world.client.post(f"/v1/change-requests/{cr_id}/break-glass", json=body, headers=world.headers(tenant, role))
def test_break_glass_route_creates_review_task_and_audit_event(world, clock, runner) -> None:
    notifier = RecordingNotifier()
    world.services.notifier = notifier
    env, run, cr = _cr(world)
    resp = _break_glass(world, cr["id"], reason="database down")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "break_glass" and body["reason"] == "database down"
    assert body["break_glass_approved_by"] == "a-admin"
    assert cr["unmet_conditions"] == ["approvals"] and body["unmet_conditions"] == []
    repo = world.repo.for_tenant(ctx_for(world))
    assert [t.id for t in repo.review_tasks.list(cr["id"])] == [body["review_task_id"]]
    assert [e.action for e in repo.audit.list("change_request", cr["id"])].count("break_glass") == 1
    assert [event for event, _ in notifier.events] == ["break_glass"]
def test_break_glass_validation_and_roles(world, clock, runner) -> None:
    env, run, cr = _cr(world)
    assert _break_glass(world, cr["id"], reason="   ").status_code == 422
    assert _break_glass(world, cr["id"]).status_code == 422
    for role in ("viewer", "builder", "approver"):
        assert _break_glass(world, cr["id"], role=role, reason="outage").status_code == 403
    repo = world.repo.for_tenant(ctx_for(world))
    assert repo.change_requests.get(cr["id"]).kind == ChangeRequestKind.standard
    assert repo.review_tasks.list(cr["id"]) == []
def test_break_glass_conflicts(world, clock, runner) -> None:
    env, run, cr = _cr(world)
    assert _break_glass(world, cr["id"], reason="outage").status_code == 200
    again = _break_glass(world, cr["id"], reason="outage again")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "break_glass_already_accepted"
    repo = world.repo.for_tenant(ctx_for(world))
    assert len(repo.review_tasks.list(cr["id"])) == 1
    closed = create_cr(world, env, run).json()
    repo.change_requests.close(closed["id"], ChangeRequestState.failed, None, None)
    terminal = _break_glass(world, closed["id"], reason="outage")
    assert terminal.status_code == 409 and terminal.json()["detail"]["code"] == "change_request_terminal"
def test_break_glass_audit_does_not_hold_a_secret(world, clock, runner) -> None:
    env, run, cr = _cr(world)
    from dpe_api.dependencies import redactor
    redactor.add_known("hunter2-unit-test-value")
    try:
        resp = _break_glass(world, cr["id"], reason="rotate hunter2-unit-test-value now")
    finally:
        redactor._values.discard("hunter2-unit-test-value")
    assert resp.status_code == 200 and "hunter2" not in resp.text
    repo = world.repo.for_tenant(ctx_for(world))
    assert all("hunter2" not in str(e.metadata) for e in repo.audit.list())
    approve(world, run["id"])
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
