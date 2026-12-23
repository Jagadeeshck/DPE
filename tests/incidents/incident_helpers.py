"""Fakes and helpers for the incident tests. Secret values are generated at run time."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from dpe.secrets import SecretBackendUnavailable
from dpe.tenancy import Role, TenantContext
from dpe_api.incidents.signature import sign
from dpe_obs.models import Evidence, GatewayResult, HealthStatus
from dpe_store.models import ConnectionStatus, EnvironmentType, SecretRef

BACKEND = "aws-secretsmanager"
COMPONENTS = [{"name": "broker", "type": "kafka", "settings": {"node_count": 3, "partitions": 6}}]


class FakeBackend:
    """Secret backend with run-time generated values."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def add(self, name: str) -> str:
        self.values[name] = secrets.token_hex(16)
        return self.values[name]

    def fetch(self, name: str) -> str:
        if name not in self.values:
            raise SecretBackendUnavailable("not found")
        return self.values[name]


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        self.calls.append({"plan_only": plan_only})
        return {"outputs": {"endpoint": "broker.internal"}}


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail = False

    def send(self, channel: Any, secret: Any, message: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError(f"delivery failed for {secret.reveal()}")
        self.sent.append({"channel": channel.id, "message": message, "target": secret.reveal()})


class FakeGateway:
    """Health gateway fake. ``status`` other than ok gives no data."""

    def __init__(self) -> None:
        self.status = "degraded"
        self.states: dict[str, HealthStatus] = {}

    def set_health(self, resource_id: str, state: str, metric: str = "cpu_saturation",
                   source: str = "broker/0") -> None:
        self.status = "ok"
        evidence = [Evidence(source=source, observed_at=datetime.now(timezone.utc), metric=metric, value=95)]
        self.states[resource_id] = HealthStatus(state=state, evidence=evidence, resource_id=resource_id)

    def health(self, ctx: TenantContext, resource_ids: list[str], range: Any) -> GatewayResult:
        if self.status != "ok":
            return GatewayResult(data=None, observability_status=self.status)
        return GatewayResult(data=[self.states[r] for r in resource_ids if r in self.states],
                             observability_status="ok")


class Clock:
    def __init__(self) -> None:
        self.shift = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(timezone.utc) + self.shift


def admin_ctx(world: Any, tenant: str) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)


def setup_env(world: Any, tenant: str = "a", components: list[dict] | None = None,
              env_type: EnvironmentType = EnvironmentType.development) -> dict[str, Any]:
    """Project, active account, environment and blueprint version 1. Returns ids."""
    repo = world.repo.for_tenant(admin_ctx(world, tenant))
    project = repo.projects.create("p")
    ref = SecretRef(backend=BACKEND, name="dpe/conn", scope=world.tenant_ids[tenant])
    conn = repo.connections.create("aws", "conn", ref)
    repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = repo.accounts.create("aws", "111122223333", conn.id)
    repo.accounts.set_status(account.id, ConnectionStatus.active)
    env = repo.environments.create(project.id, "env", env_type, account_id=account.id)
    blueprint = repo.blueprints.create_version(
        project.id, env.id, json.loads(json.dumps(components if components is not None else COMPONENTS)), {})
    return {"project": project.id, "env": env.id, "blueprint": blueprint.id}


def register(world: Any, backend: FakeBackend, tenant: str = "a") -> tuple[str, str]:
    """Create the DataObs registration through the API. Returns (registration_id, hmac_key)."""
    name = f"dpe/tenants/{world.tenant_ids[tenant]}/dataobs-hook"
    key = backend.add(name)
    resp = world.client.put("/v1/integrations/dataobs", headers=world.headers(tenant), json={
        "secret_ref": {"backend": BACKEND, "name": name, "scope": world.tenant_ids[tenant]}})
    assert resp.status_code == 200, resp.text
    return resp.json()["registration_id"], key


def hook(world: Any, registration_id: str | None, key: str, payload: dict, signature: str | None = "auto"):
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if registration_id is not None:
        headers["X-DPE-Registration"] = registration_id
    if signature == "auto":
        headers["X-DPE-Signature"] = sign(key.encode(), body)
    elif signature is not None:
        headers["X-DPE-Signature"] = signature
    return world.client.post("/v1/hooks/dataobs/incidents", content=body, headers=headers)


def open_incident(world: Any, registration_id: str, key: str, ref: str = "inc-1", **extra: Any) -> dict:
    payload = {"incident_id": ref, "title": "Broker saturated", "severity": "high", "resource_id": "res-1", **extra}
    resp = hook(world, registration_id, key, payload)
    assert resp.status_code == 202, resp.text
    return resp.json()


def incident_with_env(world: Any, backend: FakeBackend, tenant: str = "a", ref: str = "inc-1") -> dict[str, Any]:
    """Registration, environment with blueprint v1 and an incident bound to that environment."""
    ids = setup_env(world, tenant)
    reg, key = register(world, backend, tenant)
    incident = open_incident(world, reg, key, ref=ref, environment_id=ids["env"])
    return {**ids, "incident": incident["id"], "registration": reg, "key": key}


def propose(world: Any, ctx: dict[str, Any], tenant: str = "a") -> list[dict]:
    world.gateway.set_health("res-1", "unhealthy")
    resp = world.client.post(f"/v1/incidents/{ctx['incident']}/remediations", headers=world.headers(tenant))
    assert resp.status_code == 200, resp.text
    return resp.json()


def select(world: Any, ctx: dict[str, Any], remediation_id: str, tenant: str = "a"):
    return world.client.post(f"/v1/incidents/{ctx['incident']}/remediations/{remediation_id}/select",
                             headers=world.headers(tenant))


def approve_and_apply(world: Any, run: dict, version: int, tenant: str = "a") -> dict:
    approve = world.client.post(f"/v1/deployments/{run['id']}/approve", headers=world.headers(tenant, "approver"))
    assert approve.status_code == 200, approve.text
    applied = world.client.post("/v1/deployments/apply", headers=world.headers(tenant), json={
        "plan_run_id": run["id"], "blueprint_version": version})
    assert applied.status_code == 202, applied.text
    return applied.json()
