from __future__ import annotations

import pytest

from dpe.tenancy import TenantStatus


def _create(world, tenant: str = "a") -> dict[str, str]:
    h = world.headers(tenant)
    c = world.client
    ws = c.post("/v1/workspaces", json={"name": "ws", "description": "d"}, headers=h).json()["id"]
    project = c.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    env = c.post("/v1/environments", json={"name": "dev", "project_id": project}, headers=h).json()["id"]
    return {"workspaces": ws, "projects": project, "environments": env}


def _body(kind: str, ids: dict[str, str], **extra):
    body = {"name": "renamed", **extra}
    if kind == "environments":
        body["project_id"] = ids["projects"]
    return body


def test_workspace_put_and_delete(world):
    ids = _create(world)
    h = world.headers("a")
    c = world.client
    put = c.put(f"/v1/workspaces/{ids['workspaces']}", json={"name": "new"}, headers=h)
    assert put.status_code == 200 and put.json()["name"] == "new" and put.json()["description"] == "d"
    put = c.put(f"/v1/workspaces/{ids['workspaces']}", json={"name": "new", "description": "x"}, headers=h)
    assert put.json()["description"] == "x"
    assert c.delete(f"/v1/workspaces/{ids['workspaces']}", headers=h).status_code == 204
    assert c.get(f"/v1/workspaces/{ids['workspaces']}", headers=h).status_code == 404
    events = c.get("/v1/audit/events", headers=h).json()
    actions = [e["action"] for e in events if e["resource_id"] == ids["workspaces"]]
    assert actions == ["workspace.created", "workspace.updated", "workspace.updated", "workspace.deleted"]


def test_environment_put_keeps_type_unless_production_is_sent(world):
    ids = _create(world)
    h = world.headers("a")
    c = world.client
    url = f"/v1/environments/{ids['environments']}"
    kept = c.put(url, json={"name": "dev2", "project_id": "ignored", "account_id": "ignored"}, headers=h)
    assert kept.status_code == 200
    assert kept.json()["name"] == "dev2" and kept.json()["type"] == "development"
    assert kept.json()["project_id"] == ids["projects"] and kept.json()["account_id"] is None
    prod = c.put(url, json={"name": "dev2", "project_id": ids["projects"], "production": True, "region": "eu"},
                 headers=h)
    assert prod.json()["type"] == "production" and prod.json()["region"] == "eu"
    assert c.put(url, json={"name": "dev2", "project_id": ids["projects"]}, headers=h).json()["type"] == "production"
    back = c.put(url, json={"name": "dev2", "project_id": ids["projects"], "production": False}, headers=h)
    assert back.json()["type"] == "development"


def test_only_admins_can_demote_a_production_environment(world):
    ids = _create(world)
    c = world.client
    url = f"/v1/environments/{ids['environments']}"
    body = {"name": "dev", "project_id": ids["projects"]}
    made_prod = c.put(url, json={**body, "production": True}, headers=world.headers("a", "builder"))
    assert made_prod.json()["type"] == "production"
    for role in ("builder", "approver"):
        denied = c.put(url, json={**body, "production": False}, headers=world.headers("a", role))
        assert denied.status_code == 403
    assert c.get(url, headers=world.headers("a")).json()["type"] == "production"
    assert c.put(url, json=body, headers=world.headers("a", "builder")).json()["type"] == "production"
    ok = c.put(url, json={**body, "production": False}, headers=world.headers("a"))
    assert ok.status_code == 200 and ok.json()["type"] == "development"
    assert c.put(url, json={**body, "production": False}, headers=world.headers("a", "builder")).status_code == 200


def test_environment_delete_then_missing(world):
    ids = _create(world)
    h = world.headers("a")
    url = f"/v1/environments/{ids['environments']}"
    assert world.client.delete(url, headers=h).status_code == 204
    assert world.client.get(url, headers=h).status_code == 404
    actions = [e["action"] for e in world.client.get("/v1/audit/events", headers=h).json()
               if e["resource_id"] == ids["environments"]]
    assert actions == ["environment.created", "environment.deleted"]


@pytest.mark.parametrize("kind", ["workspaces", "environments"])
def test_cross_tenant_put_and_delete_are_404_and_change_nothing(world, kind):
    ids = _create(world)
    other = world.headers("b")
    c = world.client
    path = f"/v1/{kind}/{ids[kind]}"
    missing = f"/v1/{kind}/does-not-exist"
    put = c.put(path, json=_body(kind, ids), headers=other)
    assert put.status_code == 404 and put.json() == c.put(missing, json=_body(kind, ids), headers=other).json()
    delete = c.delete(path, headers=other)
    assert delete.status_code == 404 and delete.json() == c.delete(missing, headers=other).json()
    assert c.get(path, headers=world.headers("a")).json()["name"] != "renamed"
    assert c.get("/v1/audit/events", headers=other).json() == []


@pytest.mark.parametrize("kind", ["workspaces", "environments"])
def test_body_tenant_mismatch_is_403_and_viewer_is_403(world, kind):
    ids = _create(world)
    c = world.client
    path = f"/v1/{kind}/{ids[kind]}"
    mismatch = c.put(path, json=_body(kind, ids, tenant_id=world.tenant_ids["b"]), headers=world.headers("a"))
    assert mismatch.status_code == 403
    viewer = world.headers("a", "viewer")
    assert c.put(path, json=_body(kind, ids), headers=viewer).status_code == 403
    assert c.delete(path, headers=viewer).status_code == 403
    assert c.get(path, headers=world.headers("a")).json()["name"] != "renamed"


@pytest.mark.parametrize("kind", ["workspaces", "environments"])
def test_suspended_tenant_cannot_put_or_delete(world, kind):
    ids = _create(world)
    suspend = world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    assert suspend.json()["status"] == TenantStatus.suspended.value
    h = world.headers("a")
    path = f"/v1/{kind}/{ids[kind]}"
    for response in (world.client.put(path, json=_body(kind, ids), headers=h), world.client.delete(path, headers=h)):
        assert response.status_code == 403 and response.json() == {"detail": "tenant_suspended"}
    assert world.client.get(path, headers=h).status_code == 200


def test_duplicate_environment_name_is_409(world):
    ids = _create(world)
    h = world.headers("a")
    c = world.client
    second = c.post("/v1/environments", json={"name": "stage", "project_id": ids["projects"]}, headers=h).json()
    clash = c.put(f"/v1/environments/{second['id']}", json={"name": "dev", "project_id": ids["projects"]}, headers=h)
    assert clash.status_code == 409
    assert c.get(f"/v1/environments/{second['id']}", headers=h).json()["name"] == "stage"


def test_workspace_with_a_project_is_409(world):
    ids = _create(world)
    h = world.headers("a")
    c = world.client
    assert c.post("/v1/projects", json={"name": "in-ws", "parent_id": ids["workspaces"]}, headers=h).status_code == 201
    assert c.delete(f"/v1/workspaces/{ids['workspaces']}", headers=h).status_code == 409
    assert c.get(f"/v1/workspaces/{ids['workspaces']}", headers=h).status_code == 200


def test_environment_with_a_blueprint_is_409(world):
    from dpe.tenancy import Role, TenantContext
    ids = _create(world)
    repo = world.repo.for_tenant(TenantContext(world.tenant_ids["a"], "a-admin", Role.admin))
    repo.blueprints.create_version(ids["projects"], ids["environments"], [])
    h = world.headers("a")
    assert world.client.delete(f"/v1/environments/{ids['environments']}", headers=h).status_code == 409
    assert world.client.get(f"/v1/environments/{ids['environments']}", headers=h).status_code == 200
