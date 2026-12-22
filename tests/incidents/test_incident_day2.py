from __future__ import annotations

from incident_helpers import admin_ctx, setup_env


def _change(world, env: str, tenant: str = "a", **body):
    return world.client.post(f"/v1/environments/{env}/day2-changes", headers=world.headers(tenant), json=body)


def test_scale_config_change_and_upgrade_create_a_new_version_and_plan_run(world) -> None:
    ids = setup_env(world)
    cases = [
        ({"operation": "scale", "component": "broker", "settings": {"node_count": 5}}, "node_count", 5),
        ({"operation": "config_change", "component": "broker", "settings": {"retention_hours": 48}},
         "retention_hours", 48),
        ({"operation": "upgrade", "component": "broker", "version": "3.8"}, "version", "3.8"),
    ]
    for index, (body, key, value) in enumerate(cases, start=2):
        resp = _change(world, ids["env"], **body)
        assert resp.status_code == 202, resp.text
        out = resp.json()
        assert out["blueprint"]["version"] == index
        assert out["blueprint"]["components"][0]["settings"][key] == value
        assert out["run"]["action"] == "plan" and out["run"]["outputs"]["day2_operation"] == body["operation"]
        assert out["run"]["incident_id"] is None
    assert [c["plan_only"] for c in world.runner.calls] == [True, True, True]


def test_destroy_plans_the_latest_blueprint_without_a_new_version(world) -> None:
    ids = setup_env(world)
    resp = _change(world, ids["env"], operation="destroy")
    assert resp.status_code == 202, resp.text
    run = resp.json()["run"]
    assert run["action"] == "plan" and run["outputs"]["day2_operation"] == "destroy"
    assert resp.json()["blueprint"]["version"] == 1
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    assert len(repo.blueprints.versions(ids["env"])) == 1
    # approval type destroy and the destroy route stay unchanged
    destroy = world.client.post("/v1/deployments/destroy", headers=world.headers("a"), json={
        "plan_run_id": run["id"], "blueprint_version": 1})
    assert destroy.status_code == 409
    approved = world.client.post(f"/v1/deployments/{run['id']}/approve", headers=world.headers("a", "approver"),
                                 json={"type": "destroy"})
    assert approved.status_code == 200
    done = world.client.post("/v1/deployments/destroy", headers=world.headers("a"), json={
        "plan_run_id": run["id"], "blueprint_version": 1})
    assert done.status_code == 202 and done.json()["action"] == "destroy"


def test_invalid_changes_are_422_and_create_no_version(world) -> None:
    ids = setup_env(world)
    bad = [
        {"operation": "scale", "component": "broker", "settings": {"region": "x"}},
        {"operation": "scale", "component": "missing", "settings": {"node_count": 2}},
        {"operation": "upgrade", "component": "broker"},
        {"operation": "config_change", "component": "broker"},
        {"operation": "config_change", "component": "broker", "settings": {"api_key": "plain-value-123"}},
        {"operation": "scale", "settings": {"node_count": 2}},
    ]
    for body in bad:
        resp = _change(world, ids["env"], **body)
        assert resp.status_code == 422, body
        assert "plain-value-123" not in resp.text
    assert _change(world, ids["env"], operation="restart").status_code == 422
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    assert len(repo.blueprints.versions(ids["env"])) == 1


def test_environment_without_blueprint_is_409(world) -> None:
    ids = setup_env(world, components=[])
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    env = repo.environments.create(ids["project"], "empty")
    assert _change(world, env.id, operation="destroy").status_code == 409


def test_viewer_cannot_change(world) -> None:
    ids = setup_env(world)
    resp = world.client.post(f"/v1/environments/{ids['env']}/day2-changes", headers=world.headers("a", "viewer"),
                             json={"operation": "destroy"})
    assert resp.status_code == 403
