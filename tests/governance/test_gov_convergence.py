"""Promotion by content, implicit change requests, break-glass ticket follow-up and reconciliation."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from gov_fakes import FakeServiceNow, RecordingNotifier
from gov_helpers import apply, approve, audit_actions, create_cr, ctx_for, plan_env, setup_project
from dpe.secrets import Redactor
from dpe_api.governance.promotion import PromotionService, blueprint_fingerprint
from dpe_api.governance.service import GovernanceService
from dpe_api.tenant_state import TenantState
from dpe_store.models import ChangeRequestState, EnvironmentType, RunAction, RunStatus

PROD = EnvironmentType.production
DEV = EnvironmentType.development


def _path(world, ids, *envs):
    resp = world.client.put(
        f"/v1/projects/{ids['project']}/promotion-path",
        headers=world.headers("a"),
        json={"ordered_environment_ids": list(envs)},
    )
    assert resp.status_code == 200, resp.text


def _service(world) -> GovernanceService:
    ctx = ctx_for(world)
    return GovernanceService(world.repo, world.repo.for_tenant(ctx), ctx, TenantState(), world.services, Redactor())


# Promotion compares content ----------------------------------------------------------------------------------


def test_fingerprint_is_canonical_and_content_sensitive() -> None:
    a = blueprint_fingerprint([{"type": "kafka", "mode": "managed"}], {"x": 1, "y": {"b": 1, "a": 2}})
    assert a == blueprint_fingerprint([{"mode": "managed", "type": "kafka"}], {"y": {"a": 2, "b": 1}, "x": 1})
    assert a != blueprint_fingerprint([{"type": "kafka", "mode": "self"}], {"x": 1, "y": {"b": 1, "a": 2}})
    assert a != blueprint_fingerprint([{"type": "kafka", "mode": "managed"}], {"x": 2, "y": {"b": 1, "a": 2}})


def test_same_version_number_with_different_content_does_not_promote(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", DEV), ("prod", PROD)))
    dev, prod = ids["envs"]["dev"], ids["envs"]["prod"]
    _path(world, ids, dev, prod)
    # dev v1 has no observability block, prod v1 has one: equal numbers, different content
    _, dev_run = plan_env(world, ids["project"], dev, observability=False)
    approve(world, dev_run["id"])
    assert apply(world, dev_run).status_code == 202
    _, prod_run = plan_env(world, ids["project"], prod, observability=True)
    approve(world, prod_run["id"])
    blocked = apply(world, prod_run)
    detail = blocked.json()["detail"]
    assert blocked.status_code == 409 and detail["unmet"] == ["predecessor"]
    info = detail["detail"]["predecessor"]
    assert info["predecessor_applied_version"] == 1
    assert len(info["proposed_fingerprint"]) == 64 and len(info["predecessor_fingerprint"]) == 64
    assert info["proposed_fingerprint"] != info["predecessor_fingerprint"]
    repo = world.repo.for_tenant(ctx_for(world))
    assert not PromotionService(repo).is_promotable(ids["project"], prod, 1)
    # the change request shows the same condition and detail
    cr = create_cr(world, prod, prod_run).json()
    assert cr["unmet_conditions"] == ["predecessor"] and cr["unmet_detail"]["predecessor"] == info


def test_equal_content_promotes_even_when_version_numbers_differ(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", DEV), ("prod", PROD)))
    dev, prod = ids["envs"]["dev"], ids["envs"]["prod"]
    _path(world, ids, dev, prod)
    _, first = plan_env(world, ids["project"], dev, observability=False)  # dev v1: different content
    approve(world, first["id"])
    assert apply(world, first).status_code == 202
    bp2, second = plan_env(world, ids["project"], dev, observability=True)  # dev v2: the content prod will use
    approve(world, second["id"])
    assert bp2["version"] == 2 and apply(world, second, version=2).status_code == 202
    _, prod_run = plan_env(world, ids["project"], prod, observability=True)  # prod v1
    approve(world, prod_run["id"])
    assert apply(world, prod_run, version=1).status_code == 202
    repo = world.repo.for_tenant(ctx_for(world))
    assert PromotionService(repo).is_promotable(ids["project"], prod, 1)


# Implicit change requests ------------------------------------------------------------------------------------


def test_production_apply_without_a_change_request_creates_one_with_evidence(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", DEV), ("prod", PROD)))
    for env in ids["envs"].values():
        _, run = plan_env(world, ids["project"], env)
        approve(world, run["id"])
        assert apply(world, run).status_code == 202
    repo = world.repo.for_tenant(ctx_for(world))
    created = repo.change_requests.list()
    assert [c.environment_id for c in created] == [ids["envs"]["prod"]]  # nothing for development
    record = created[0]
    assert record.state == ChangeRequestState.applied and record.apply_run_id and record.evidence_checksum
    assert repo.evidence.get_for(record.id) is not None
    assert "governance.change_request_implicit" in audit_actions(world)
    exported = world.client.get(f"/v1/change-requests/{record.id}/evidence", headers=world.headers("a", "viewer"))
    assert exported.status_code == 200 and exported.json()["checksum"] == record.evidence_checksum


def test_implicit_change_request_still_meets_the_ticket_gate_and_a_blocked_apply_creates_nothing(
    world, clock, runner
) -> None:
    resp = world.client.put(
        "/v1/integrations/servicenow",
        json={
            "instance_url": "https://acme.service-now.com",
            "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]},
        },
        headers=world.headers("a"),
    )
    assert resp.status_code == 200, resp.text
    world.services.ticket_client_factory = FakeServiceNow().factory()
    ids = setup_project(world)
    _, run = plan_env(world, ids["project"], ids["envs"]["env"])
    approve(world, run["id"])
    blocked = apply(world, run)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "ticket_invalid"
    assert world.repo.for_tenant(ctx_for(world)).change_requests.list() == []


# Break-glass ticket follow-up ----------------------------------------------------------------------------------


class _Now:
    def __init__(self) -> None:
        self.value = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.value


def _closed_break_glass(settings: dict | None = None, ticket_ref: str | None = None):
    """A closed break-glass change request on production, with its review task, and a service on a movable clock."""
    from dpe.tenancy import Role, TenantContext
    from dpe_api.governance.deps import GovernanceServices
    from dpe_store import InMemoryRepository

    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t", settings or {})
    ctx = TenantContext(tenant.id, "admin-user", Role.admin)
    tenant_repo = repo.for_tenant(ctx)
    project = tenant_repo.projects.create("p")
    env = tenant_repo.environments.create(project.id, "e", PROD)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [], {})
    plan = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    apply_run = tenant_repo.runs.create(blueprint.id, RunAction.apply, plan_run_id=plan.id)
    record = tenant_repo.change_requests.create(
        env.id, plan.id, blueprint.version, {"plan_summary": {}}, ticket_ref=ticket_ref
    )
    tenant_repo.change_requests.accept_break_glass(record.id, "outage")
    tenant_repo.change_requests.update(record.id, apply_run_id=apply_run.id)
    tenant_repo.runs.transition(apply_run.id, RunStatus.running)
    tenant_repo.runs.transition(apply_run.id, RunStatus.succeeded)
    notifier, now = RecordingNotifier(), _Now()
    services = GovernanceServices(clock=now, notifier=notifier)
    service = GovernanceService(repo, tenant_repo, ctx, TenantState(), services, Redactor())
    closed = service.finalize(record.id)
    assert closed.state == ChangeRequestState.applied
    return tenant_repo, service, closed, now, notifier


@pytest.mark.parametrize(("settings", "hours"), [(None, 24), ({"break_glass_ticket_hours": 2}, 2)])
def test_break_glass_without_a_ticket_is_flagged_overdue_after_the_limit(settings, hours) -> None:
    tenant_repo, service, closed, now, notifier = _closed_break_glass(settings)
    (task,) = tenant_repo.review_tasks.list(closed.id)
    now.value = closed.updated_at + timedelta(hours=hours) - timedelta(minutes=1)
    assert service.reconcile() == 0 and tenant_repo.review_tasks.get(task.id).state == "open"
    now.value = closed.updated_at + timedelta(hours=hours)
    assert service.reconcile() == 1
    assert tenant_repo.review_tasks.get(task.id).state == "overdue"
    events = [
        e for e in tenant_repo.audit.list("change_request", closed.id) if e.action == "break_glass.ticket_overdue"
    ]
    assert len(events) == 1 and events[0].metadata["review_task_id"] == task.id
    assert "break_glass.ticket_overdue" in [event for event, _ in notifier.events]
    assert (
        service.reconcile() == 0
        and len(
            [e for e in tenant_repo.audit.list("change_request", closed.id) if e.action == "break_glass.ticket_overdue"]
        )
        == 1
    )


def test_a_ticket_recorded_in_time_or_before_the_change_prevents_the_flag() -> None:
    tenant_repo, service, closed, now, _ = _closed_break_glass()
    (task,) = tenant_repo.review_tasks.list(closed.id)
    service.attach_ticket(closed, "CHG0009")  # the change request is closed: the ticket goes to the review task
    assert tenant_repo.review_tasks.get(task.id).ticket_ref == "CHG0009"
    assert tenant_repo.change_requests.get(closed.id) == closed  # the closed record is untouched
    assert "break_glass.ticket_recorded" in [e.action for e in tenant_repo.audit.list("change_request", closed.id)]
    now.value = closed.updated_at + timedelta(days=3)
    assert service.reconcile() == 0 and tenant_repo.review_tasks.get(task.id).state == "open"
    tenant_repo2, service2, closed2, now2, _ = _closed_break_glass(ticket_ref="CHG0010")
    now2.value = closed2.updated_at + timedelta(days=3)
    assert service2.reconcile() == 0


def test_the_ticket_route_records_a_post_change_ticket_for_a_closed_break_glass_change(world, clock, runner) -> None:
    clock.now = datetime.now(timezone.utc)
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run).json()
    resp = world.client.post(
        f"/v1/change-requests/{cr['id']}/break-glass", json={"reason": "outage"}, headers=world.headers("a")
    )
    assert resp.status_code == 200
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    url = f"/v1/change-requests/{cr['id']}/ticket"
    closed = world.client.get(f"/v1/change-requests/{cr['id']}", headers=world.headers("a")).json()
    assert closed["state"] == "applied"
    posted = world.client.post(url, json={"ticket_ref": "CHG0042"}, headers=world.headers("a"))
    assert posted.status_code == 200, posted.text
    repo = world.repo.for_tenant(ctx_for(world))
    assert [t.ticket_ref for t in repo.review_tasks.list(cr["id"])] == ["CHG0042"]
    assert repo.change_requests.get(cr["id"]).ticket_ref is None
    # a standard change request stays immutable once closed
    other = create_cr(world, env, run).json()
    repo.change_requests.close(other["id"], ChangeRequestState.failed, None, None)
    refused = world.client.post(
        f"/v1/change-requests/{other['id']}/ticket", json={"ticket_ref": "CHG1"}, headers=world.headers("a")
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "change_request_terminal"


# Reconciliation ------------------------------------------------------------------------------------------------


def test_reconcile_closes_ended_runs_and_retries_ticket_updates_until_they_succeed(world, clock, runner) -> None:
    fake = FakeServiceNow()
    world.services.ticket_client_factory = fake.factory()
    world.client.put(
        "/v1/integrations/servicenow",
        json={
            "instance_url": "https://acme.service-now.com",
            "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]},
        },
        headers=world.headers("a"),
    )
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run, ticket_ref="CHG1").json()
    fake.set_ticket("CHG1", "approved", clock.now - timedelta(hours=1), clock.now + timedelta(hours=1), cr["id"])
    repo = world.repo.for_tenant(ctx_for(world))
    plan = repo.runs.get(run["id"])
    apply_run = repo.runs.create(plan.blueprint_id, RunAction.apply, plan_run_id=plan.id)
    repo.change_requests.update(cr["id"], apply_run_id=apply_run.id)
    service = _service(world)
    assert service.reconcile() == 0  # the run is still queued
    repo.runs.transition(apply_run.id, RunStatus.running)
    repo.runs.transition(apply_run.id, RunStatus.succeeded)
    fake.fail_updates = True
    assert service.reconcile() == 1  # closed, evidence stored; the ticket update failed
    assert repo.change_requests.get(cr["id"]).state == ChangeRequestState.applied and fake.updates == []
    assert service.reconcile() == 1 and fake.updates == []  # retried, failed again
    fake.fail_updates = False
    assert service.reconcile() == 1 and [n for n, _ in fake.updates] == ["CHG1"]
    assert service.reconcile() == 0 and len(fake.updates) == 1  # idempotent once it succeeded
    assert audit_actions(world).count("governance.ticket_updated") == 1


def test_a_governed_apply_sweeps_pending_work_of_the_tenant(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, first = plan_env(world, ids["project"], env)
    approve(world, first["id"])
    stuck = create_cr(world, env, first).json()
    repo = world.repo.for_tenant(ctx_for(world))
    plan = repo.runs.get(first["id"])
    ended = repo.runs.create(plan.blueprint_id, RunAction.apply, plan_run_id=plan.id)
    repo.change_requests.update(stuck["id"], apply_run_id=ended.id)
    repo.runs.transition(ended.id, RunStatus.running)
    repo.runs.transition(ended.id, RunStatus.failed, error="boom")
    assert repo.change_requests.get(stuck["id"]).state == ChangeRequestState.open
    _, second = plan_env(world, ids["project"], env)
    approve(world, second["id"])
    assert apply(world, second, version=2).status_code == 202
    assert repo.change_requests.get(stuck["id"]).state == ChangeRequestState.failed
    assert repo.evidence.get_for(stuck["id"]) is not None
