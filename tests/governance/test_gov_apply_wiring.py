"""The governance gate is wired into apply and destroy through can_apply/check_apply."""

from __future__ import annotations
from datetime import timedelta
from gov_helpers import apply, approve, audit_actions, create_cr, plan_env, put_profile, setup_project
from dpe_store.models import EnvironmentType

PROD = EnvironmentType.production


def _unmet(resp) -> list[str]:
    return resp.json()["detail"]["unmet"]


def test_default_flow_without_change_request_is_unchanged(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", EnvironmentType.development), ("prod", PROD)))
    for env in ids["envs"].values():
        _, run = plan_env(world, ids["project"], env)
        approve(world, run["id"])
        resp = apply(world, run)
        assert resp.status_code == 202, resp.text
    assert audit_actions(world).count("governance.gate_evaluated") == 2


def test_two_approvals_required_in_production(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    assert put_profile(world, env, required_approvals=2).status_code == 200
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"], role="approver")
    blocked = apply(world, run)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "governance_blocked" and "approvals" in _unmet(blocked)
    approve(world, run["id"], role="admin")
    assert apply(world, run).status_code == 202


def test_repeat_approval_by_the_same_person_counts_once(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    put_profile(world, env, required_approvals=2)
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    approve(world, run["id"])
    assert _unmet(apply(world, run)) == ["approvals"]


def test_change_window_blocks_outside_and_allows_inside(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    start, end = clock.now + timedelta(hours=2), clock.now + timedelta(hours=4)
    resp = put_profile(
        world, env, required_approvals=1, allowed_windows=[{"start": start.isoformat(), "end": end.isoformat()}]
    )
    assert resp.status_code == 200, resp.text
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    assert _unmet(apply(world, run)) == ["window"]
    clock.now = start + timedelta(minutes=30)
    assert apply(world, run).status_code == 202


def test_freeze_blocks_apply_only_while_active(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    freeze = world.client.post(
        "/v1/freezes",
        headers=world.headers("a"),
        json={
            "environment_ids": [env],
            "start": (clock.now - timedelta(hours=1)).isoformat(),
            "end": (clock.now + timedelta(hours=1)).isoformat(),
            "reason": "release freeze",
        },
    )
    assert freeze.status_code == 201, freeze.text
    assert _unmet(apply(world, run)) == ["freeze"]
    clock.now += timedelta(hours=2)
    assert apply(world, run).status_code == 202


def test_predecessor_must_have_applied_the_same_version(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", EnvironmentType.development), ("prod", PROD)))
    dev, prod = ids["envs"]["dev"], ids["envs"]["prod"]
    path = world.client.put(
        f"/v1/projects/{ids['project']}/promotion-path",
        headers=world.headers("a"),
        json={"ordered_environment_ids": [dev, prod]},
    )
    assert path.status_code == 200, path.text
    _, prod_run = plan_env(world, ids["project"], prod)
    approve(world, prod_run["id"])
    assert _unmet(apply(world, prod_run)) == ["predecessor"]
    _, dev_run = plan_env(world, ids["project"], dev)
    approve(world, dev_run["id"])
    assert apply(world, dev_run).status_code == 202
    assert apply(world, prod_run).status_code == 202


def test_destroy_is_governed_too(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    put_profile(world, env, required_approvals=2)
    _, run = plan_env(world, ids["project"], env)
    body = {"type": "destroy"}
    world.client.post(f"/v1/deployments/{run['id']}/approve", json=body, headers=world.headers("a", "approver"))
    resp = apply(world, run, action="destroy")
    assert resp.status_code == 409 and _unmet(resp) == ["approvals"]


def test_ticket_requirement_reports_ticket_codes(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    put_profile(world, env, required_approvals=1, require_ticket=True, ticket_system="servicenow")
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    assert apply(world, run).json()["detail"]["code"] == "ticket_invalid"
    cr = create_cr(world, env, run, ticket_ref="CHG0001").json()
    unverified = apply(world, run, change_request_id=cr["id"])
    assert unverified.status_code == 409 and unverified.json()["detail"]["code"] == "ticket_unverified"


def test_break_glass_skips_the_gate_but_not_the_approval(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    put_profile(world, env, required_approvals=3, require_ticket=True, ticket_system="servicenow")
    world.client.post(
        "/v1/freezes",
        headers=world.headers("a"),
        json={
            "environment_ids": [env],
            "start": (clock.now - timedelta(hours=1)).isoformat(),
            "end": (clock.now + timedelta(hours=1)).isoformat(),
        },
    )
    _, run = plan_env(world, ids["project"], env)
    cr = create_cr(world, env, run).json()
    assert (
        world.client.post(
            f"/v1/change-requests/{cr['id']}/break-glass",
            headers=world.headers("a"),
            json={"reason": "production outage"},
        ).status_code
        == 200
    )
    assert apply(world, run, change_request_id=cr["id"]).json()["detail"]["code"] == "approval_required"
    approve(world, run["id"])
    assert apply(world, run).status_code == 409
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 202, resp.text
    actions = audit_actions(world)
    assert "break_glass" in actions and "break_glass.apply" in actions
    stored = world.client.get(f"/v1/change-requests/{cr['id']}", headers=world.headers("a")).json()
    assert stored["apply_run_id"] == resp.json()["id"]


def test_change_request_of_another_plan_run_is_ignored(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    put_profile(world, env, required_approvals=2)
    _, first = plan_env(world, ids["project"], env)
    _, second = plan_env(world, ids["project"], env)
    cr = create_cr(world, env, first).json()
    world.client.post(
        f"/v1/change-requests/{cr['id']}/break-glass", headers=world.headers("a"), json={"reason": "outage"}
    )
    approve(world, second["id"])
    blocked = apply(world, second, version=2, change_request_id=cr["id"])
    assert blocked.status_code == 409 and _unmet(blocked) == ["approvals"]
