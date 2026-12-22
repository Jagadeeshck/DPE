from __future__ import annotations

import pytest

from dpe.tenancy import TenantStatus


def _seed(world, tenant: str) -> dict[str, str]:
    h = world.headers(tenant)
    c = world.client
    ws = c.post("/v1/workspaces", json={"name": "ws"}, headers=h).json()["id"]
    project = c.post("/v1/projects", json={"name": "p", "parent_id": ws}, headers=h).json()["id"]
    env = c.post("/v1/environments", json={"name": "dev", "project_id": project}, headers=h).json()["id"]
    return {"workspaces": ws, "projects": project, "environments": env}


def test_me_and_roles(world):
    body = world.client.get("/v1/me", headers=world.headers("a", "builder")).json()
    assert body["tenant_id"] == world.tenant_ids["a"]
    assert body["permissions"] == ["read", "write"]


def test_role_matrix(world):
    c = world.client
    assert c.post("/v1/projects", json={"name": "x"}, headers=world.headers("a", "viewer")).status_code == 403
    assert c.post("/v1/projects", json={"name": "x"}, headers=world.headers("a", "builder")).status_code == 201
    assert c.get("/v1/projects", headers=world.headers("a", "viewer")).status_code == 200
    # builder cannot administer: tenant creation needs admin of the default tenant
    assert c.post("/v1/tenants", json={"name": "n"}, headers=world.headers("default", "builder")).status_code == 403
    assert c.post("/v1/tenants", json={"name": "n"}, headers=world.headers("a", "admin")).status_code == 403
    assert c.post("/v1/tenants", json={"name": "n"}, headers=world.headers("default", "admin")).status_code == 201


@pytest.mark.parametrize("kind", ["workspaces", "projects", "environments"])
def test_cross_tenant_looks_like_missing(world, kind):
    ids = _seed(world, "a")
    other = world.headers("b")
    c = world.client
    missing = c.get(f"/v1/{kind}/does-not-exist", headers=other)
    assert missing.status_code == 404
    path = f"/v1/{kind}/{ids[kind]}"
    payload = {"name": "n", "project_id": ids["projects"]}
    for response, ref in (
        (c.get(path, headers=other), c.get(f"/v1/{kind}/does-not-exist", headers=other)),
        (c.put(path, json=payload, headers=other), c.put(f"/v1/{kind}/does-not-exist", json=payload, headers=other)),
        (c.delete(path, headers=other), c.delete(f"/v1/{kind}/does-not-exist", headers=other)),
    ):
        assert response.status_code == 404
        assert response.json() == ref.json() == missing.json()
    assert c.get(path, headers=world.headers("a")).status_code == 200


def test_tenant_id_mismatch_is_403(world):
    ids = _seed(world, "a")
    h = world.headers("a")
    other_tenant = world.tenant_ids["b"]
    c = world.client
    assert c.post("/v1/projects", json={"name": "x", "tenant_id": other_tenant}, headers=h).status_code == 403
    assert c.put(f"/v1/projects/{ids['projects']}", json={"name": "x", "tenant_id": other_tenant}, headers=h
                 ).status_code == 403
    assert c.get(f"/v1/projects?tenant_id={other_tenant}", headers=h).status_code == 403
    own = world.tenant_ids["a"]
    assert c.post("/v1/projects", json={"name": "ok", "tenant_id": own}, headers=h).status_code == 201
    assert c.get(f"/v1/projects?tenant_id={own}", headers=h).status_code == 200


def test_suspended_tenant_reads_but_cannot_write(world):
    _seed(world, "a")
    r = world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    assert r.status_code == 200 and r.json()["status"] == TenantStatus.suspended.value
    h = world.headers("a")
    assert world.client.get("/v1/projects", headers=h).status_code == 200
    denied = world.client.post("/v1/projects", json={"name": "x"}, headers=h)
    assert denied.status_code == 403 and denied.json() == {"detail": "tenant_suspended"}
    assert world.client.get("/v1/me", headers=h).json()["tenant_status"] == "suspended"


def test_project_update_delete_and_audit(world):
    h = world.headers("a")
    c = world.client
    pid = c.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    assert c.put(f"/v1/projects/{pid}", json={"name": "q"}, headers=h).json()["name"] == "q"
    assert c.delete(f"/v1/projects/{pid}", headers=h).status_code == 204
    assert c.get(f"/v1/projects/{pid}", headers=h).status_code == 404
    actions = [e["action"] for e in c.get("/v1/audit/events", headers=h).json()]
    assert actions == ["project.created", "project.updated", "project.deleted"]
    assert c.get("/v1/audit/events", headers=world.headers("b")).json() == []


def test_unknown_tenant_in_environment_create_is_404(world):
    foreign = _seed(world, "a")["projects"]
    r = world.client.post("/v1/environments", json={"name": "x", "project_id": foreign}, headers=world.headers("b"))
    assert r.status_code == 404
    dup = world.client.post("/v1/environments", json={"name": "dev", "project_id": foreign}, headers=world.headers("a"))
    assert dup.status_code == 409
