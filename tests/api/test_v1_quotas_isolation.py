from __future__ import annotations
from dpe_api.dependencies import get_runner


def _put(world, tenant: str, name: str, limit: int, role: str = "admin"):
    return world.client.put("/v1/quotas", json={"name": name, "limit": limit}, headers=world.headers(tenant, role))


def test_project_quota_n_plus_one_is_429_and_other_tenant_unaffected(world) -> None:
    assert _put(world, "a", "projects", 1).status_code == 200
    h = world.headers("a")
    assert world.client.post("/v1/projects", json={"name": "one"}, headers=h).status_code == 201
    over = world.client.post("/v1/projects", json={"name": "two"}, headers=h)
    assert over.status_code == 429
    assert over.json()["detail"]["code"] == "quota_exceeded" and over.json()["detail"]["quota"] == "projects"
    for _ in range(3):
        assert world.client.post("/v1/projects", json={"name": "x"}, headers=world.headers("b")).status_code == 201


def test_environment_quota(world) -> None:
    h = world.headers("a")
    project = world.client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    _put(world, "a", "environments", 1)
    first = world.client.post("/v1/environments", json={"name": "d", "project_id": project}, headers=h)
    assert first.status_code == 201
    over = world.client.post("/v1/environments", json={"name": "e", "project_id": project}, headers=h)
    assert over.status_code == 429 and over.json()["detail"]["quota"] == "environments"


def test_concurrent_runs_quota_blocks_plan(world) -> None:
    from dpe.tenancy import Role, TenantContext
    world.client.app.dependency_overrides[get_runner] = lambda: (lambda **_: {"outputs": {}})
    repo = world.repo.for_tenant(TenantContext(world.tenant_ids["a"], "a-admin", Role.admin))
    project = repo.projects.create("p")
    env = repo.environments.create(project.id, "e")
    bp = repo.blueprints.create_version(project.id, env.id, [])
    _put(world, "a", "concurrent_runs", 0)
    over = world.client.post("/v1/deployments/plan", headers=world.headers("a"),
                             json={"blueprint_id": bp.id, "blueprint_version": bp.version})
    assert over.status_code == 429 and over.json()["detail"]["quota"] == "concurrent_runs"


def test_quota_admin_only_validated_and_tenant_checked(world) -> None:
    assert _put(world, "a", "projects", 1, role="builder").status_code == 403
    assert _put(world, "a", "bogus", 1).status_code == 422
    assert _put(world, "a", "projects", -1).status_code == 422
    mismatch = world.client.put("/v1/quotas", headers=world.headers("a"), json={
        "name": "projects", "limit": 1, "tenant_id": world.tenant_ids["b"]})
    assert mismatch.status_code == 403


def test_usage_shows_only_own_quotas(world) -> None:
    _put(world, "a", "projects", 5)
    world.client.post("/v1/projects", json={"name": "p"}, headers=world.headers("a"))
    mine = world.client.get("/v1/usage", headers=world.headers("a")).json()
    assert mine["quotas"] == [{"name": "projects", "limit": 5, "used": 1}]
    theirs = world.client.get("/v1/usage", headers=world.headers("b")).json()
    assert theirs["quotas"] == [] and theirs["records"] == []


def test_suspended_tenant_cannot_set_quota(world) -> None:
    world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    r = _put(world, "a", "projects", 1)
    assert r.status_code == 403 and r.json() == {"detail": "tenant_suspended"}
