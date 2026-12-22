from __future__ import annotations

import pytest

from dpe_api.incidents.diff import DiffError, StaleDiffError, apply_blueprint_diff
from incident_helpers import admin_ctx, approve_and_apply, incident_with_env, propose, select


def test_select_creates_next_version_and_a_linked_plan_run(world) -> None:
    ctx = incident_with_env(world, world.backend)
    proposal = propose(world, ctx)[0]
    resp = select(world, ctx, proposal["remediation_id"])
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["blueprint"]["version"] == 2
    assert body["blueprint"]["components"][0]["settings"] == {"node_count": 4, "partitions": 6}
    run = body["run"]
    assert run["action"] == "plan" and run["incident_id"] == ctx["incident"]
    assert body["remediation"]["state"] == "selected" and body["remediation"]["run_id"] == run["id"]
    # only the queued plan ran, in plan-only mode
    assert world.runner.calls == [{"plan_only": True}]
    detail = world.client.get(f"/v1/incidents/{ctx['incident']}", headers=world.headers("a")).json()
    assert detail["remediations"][0]["state"] == "selected"


def test_apply_stays_blocked_until_a_normal_approval_and_the_apply_run_is_linked(world) -> None:
    ctx = incident_with_env(world, world.backend)
    run = select(world, ctx, propose(world, ctx)[0]["remediation_id"]).json()["run"]
    blocked = world.client.post("/v1/deployments/apply", headers=world.headers("a"), json={
        "plan_run_id": run["id"], "blueprint_version": 2})
    assert blocked.status_code == 409
    assert [c["plan_only"] for c in world.runner.calls] == [True]
    applied = approve_and_apply(world, run, 2)
    assert applied["action"] == "apply" and applied["incident_id"] == ctx["incident"]
    assert [c["plan_only"] for c in world.runner.calls] == [True, False]


def test_select_twice_and_stale_blueprint_are_409(world) -> None:
    ctx = incident_with_env(world, world.backend)
    proposal = propose(world, ctx)[0]
    assert select(world, ctx, proposal["remediation_id"]).status_code == 202
    again = select(world, ctx, proposal["remediation_id"])
    assert again.status_code == 409 and again.json()["detail"]["code"] == "remediation_already_selected"


def test_blueprint_changed_after_proposal_is_remediation_stale(world) -> None:
    ctx = incident_with_env(world, world.backend)
    proposal = propose(world, ctx)[0]
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    repo.blueprints.create_version(ctx["project"], ctx["env"], [{"name": "broker", "type": "kafka",
                                                                 "settings": {"node_count": 5}}], {})
    resp = select(world, ctx, proposal["remediation_id"])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "remediation_stale"
    assert len(repo.blueprints.versions(ctx["env"])) == 2 and world.runner.calls == []


def test_inactive_account_blocks_selection_without_creating_a_version(world) -> None:
    ctx = incident_with_env(world, world.backend)
    proposal = propose(world, ctx)[0]
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    from dpe_store.models import ConnectionStatus
    repo.accounts.set_status(repo.environments.get(ctx["env"]).account_id, ConnectionStatus.failed)
    resp = select(world, ctx, proposal["remediation_id"])
    assert resp.status_code == 409 and len(repo.blueprints.versions(ctx["env"])) == 1


def test_selected_remediation_is_not_reachable_through_another_incident(world) -> None:
    ctx = incident_with_env(world, world.backend)
    other = incident_with_env(world, world.backend, ref="inc-2")
    proposal = propose(world, ctx)[0]
    assert select(world, other, proposal["remediation_id"]).status_code == 404


def test_apply_blueprint_diff_checks_from_values() -> None:
    components = [{"name": "broker", "settings": {"node_count": 3}}, {"name": "db", "settings": {}}]
    diff = {"update": {"broker": {"node_count": {"from": 3, "to": 4}}}}
    updated = apply_blueprint_diff(components, diff)
    assert updated[0]["settings"]["node_count"] == 4 and components[0]["settings"]["node_count"] == 3
    with pytest.raises(StaleDiffError):
        apply_blueprint_diff(components, {"update": {"broker": {"node_count": {"from": 2, "to": 4}}}})
    with pytest.raises(StaleDiffError):
        apply_blueprint_diff(components, {"update": {"missing": {"node_count": {"from": 1, "to": 2}}}})
    # the agent's default of 1 for an absent setting
    assert apply_blueprint_diff(components, {"update": {"db": {"partitions": {"from": 1, "to": 2}}}})[1][
        "settings"] == {"partitions": 2}
    with pytest.raises(DiffError):
        apply_blueprint_diff(components, {"delete": {}})
    with pytest.raises(DiffError):
        apply_blueprint_diff(components, {"update": {"broker": {"node_count": {"from": 3, "to": {"x": 1}}}}})
