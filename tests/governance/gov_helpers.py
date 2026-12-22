"""Helpers shared by the governance API tests."""

from __future__ import annotations
from dpe.tenancy import Role, TenantContext
from dpe_store.models import ConnectionStatus, EnvironmentType, SecretRef


def ctx_for(world, tenant: str = "a", role: Role = Role.admin) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-{role.value}", role)


def setup_project(world, tenant: str = "a", envs=(("env", EnvironmentType.production),)) -> dict:
    """One project with an active account and the given (name, type) environments."""
    repo = world.repo.for_tenant(ctx_for(world, tenant))
    project = repo.projects.create("p")
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/conn", scope=world.tenant_ids[tenant])
    conn = repo.connections.create("aws", "conn", ref)
    repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = repo.accounts.create("aws", "111122223333", conn.id)
    repo.accounts.set_status(account.id, ConnectionStatus.active)
    out = {"project": project.id, "envs": {}}
    for name, env_type in envs:
        out["envs"][name] = repo.environments.create(project.id, name, env_type, account_id=account.id).id
    return out


def plan_env(world, project_id: str, env_id: str, tenant: str = "a", observability: bool = True) -> tuple[dict, dict]:
    constraints = {"observability": {"enabled": True}} if observability else {}
    body = {
        "project_id": project_id,
        "environment_id": env_id,
        "components": [{"type": "kafka", "mode": "managed"}],
        "constraints": constraints,
    }
    bp = world.client.post("/v1/blueprints", json=body, headers=world.headers(tenant))
    assert bp.status_code == 201, bp.text
    run = world.client.post(
        "/v1/deployments/plan",
        headers=world.headers(tenant),
        json={"blueprint_id": bp.json()["id"], "blueprint_version": bp.json()["version"]},
    )
    assert run.status_code == 202, run.text
    return bp.json(), run.json()


def approve(world, run_id: str, tenant: str = "a", role: str = "approver"):
    resp = world.client.post(f"/v1/deployments/{run_id}/approve", json={}, headers=world.headers(tenant, role))
    assert resp.status_code == 200, resp.text
    return resp.json()


def apply(
    world, run: dict, version: int = 1, tenant: str = "a", change_request_id: str | None = None, action: str = "apply"
):
    body = {"plan_run_id": run["id"], "blueprint_version": version}
    if change_request_id:
        body["change_request_id"] = change_request_id
    return world.client.post(f"/v1/deployments/{action}", json=body, headers=world.headers(tenant))


def put_profile(world, env_id: str, tenant: str = "a", **fields):
    return world.client.put(f"/v1/governance/profiles/{env_id}", json=fields, headers=world.headers(tenant))


def create_cr(world, env_id: str, run: dict, version: int = 1, tenant: str = "a", **extra):
    return world.client.post(
        "/v1/change-requests",
        headers=world.headers(tenant),
        json={"environment_id": env_id, "plan_run_id": run["id"], "blueprint_version": version, **extra},
    )


def audit_actions(world, tenant: str = "a") -> list[str]:
    return [e.action for e in world.repo.for_tenant(ctx_for(world, tenant)).audit.list()]
