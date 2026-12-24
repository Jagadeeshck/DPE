from __future__ import annotations

import pytest

from repo_world import world  # noqa: F401  (memory and PostgreSQL)

from dpe.secrets import SecretResolver
from dpe.tenancy import TenantStatus
from dpe_api.dependencies import get_connection_verifier, get_state_backend_verifier
from dpe_api.routes_connections import DeferredConnectionVerifier
from dpe_api.routes_state_backends import InProcessStateBackendVerifier
from dpe_providers import default_registry
from dpe_state import BackendDeps, ModePolicy, build_backend

PLACEHOLDER = "unit-test-placeholder-value"
CONFIG = {"bucket": "tenant-state", "lock_table": "tenant-locks", "region": "eu-west-1"}


class Always:
    def verify_connection(self, connection, ctx) -> bool:
        return True


class FakeStorage:
    def __init__(self, access=True, lock=True, encryption=True, message: str = "") -> None:
        self.results = {"access": access, "lock": lock, "encryption": encryption}
        self.message = message

    def _check(self, name: str) -> bool:
        if self.message:
            raise RuntimeError(self.message)
        return self.results[name]

    def check_access(self, account, config, resolver) -> bool:
        return self._check("access")

    def check_lock(self, account, config, resolver) -> bool:
        return self._check("lock")

    def check_encryption(self, account, config, resolver) -> bool:
        return self._check("encryption")


def _setup(world, tenant: str = "a") -> dict:
    """Active connection and account, one environment bound to the account."""
    h = world.headers(tenant)
    world.client.app.dependency_overrides[get_connection_verifier] = lambda: Always()
    conn = world.client.post("/v1/connections", headers=h, json={
        "provider_id": "aws", "name": "c",
        "secret_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids[tenant]}/conn", "scope": world.tenant_ids[tenant]},
    }).json()
    assert world.client.post(f"/v1/connections/{conn['id']}/verify", headers=h).json()["status"] == "active"
    account = world.client.post("/v1/accounts", headers=h, json={
        "provider_id": "aws", "external_id": "111122223333", "connection_id": conn["id"]}).json()
    project = world.client.post("/v1/projects", json={"name": "p"}, headers=h).json()
    env = world.client.post("/v1/environments", json={"name": "dev", "project_id": project["id"]}, headers=h).json()
    bound = world.client.put(f"/v1/environments/{env['id']}/account", json={"account_id": account["id"]}, headers=h)
    assert bound.status_code == 200, bound.text
    return {"env": env["id"], "account": account["id"], "connection": conn["id"]}


def _put(world, ids: dict, tenant: str = "a", role: str = "admin", **overrides):
    body = {"strategy": "tenant_account", "account_id": ids["account"], "config": dict(CONFIG), **overrides}
    return world.client.put(f"/v1/environments/{ids['env']}/state-backend", json=body,
                            headers=world.headers(tenant, role))


def _inprocess(world, storage: FakeStorage, policy: ModePolicy | None = None) -> None:
    policy = policy or ModePolicy()
    deps = BackendDeps(registry=default_registry(), policy=policy, storage=storage)
    world.client.app.dependency_overrides[get_state_backend_verifier] = lambda: InProcessStateBackendVerifier(
        lambda record, account: build_backend(record, account, deps), SecretResolver({}), policy)


def test_put_get_and_identical_put_returns_same_record(world) -> None:
    ids = _setup(world)
    first = _put(world, ids)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending" and first.json()["account_id"] == ids["account"]
    again = _put(world, ids)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    got = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=world.headers("a", "builder"))
    assert got.status_code == 200 and got.json()["id"] == first.json()["id"]
    different = _put(world, ids, config={"bucket": "other-bucket"})
    assert different.status_code == 409


def test_cross_tenant_get_put_and_verify_look_missing(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    hb = world.headers("b")
    missing_get = world.client.get("/v1/environments/nope/state-backend", headers=hb)
    other_get = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=hb)
    assert other_get.status_code == 404 and other_get.json() == missing_get.json()
    missing_put = world.client.put("/v1/environments/nope/state-backend", headers=hb, json={
        "strategy": "tenant_account", "account_id": ids["account"], "config": CONFIG})
    other_put = _put(world, ids, tenant="b")
    assert other_put.status_code == 404 and other_put.json() == missing_put.json()
    missing_verify = world.client.post("/v1/state-backends/nope/verify", headers=hb)
    other_verify = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=hb)
    assert other_verify.status_code == 404 and other_verify.json() == missing_verify.json()


def test_body_tenant_mismatch_is_403(world) -> None:
    ids = _setup(world)
    resp = _put(world, ids, tenant_id=world.tenant_ids["b"])
    assert resp.status_code == 403


def test_suspended_tenant_cannot_write(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    put = _put(world, ids)
    verify = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert put.status_code == 403 and put.json()["detail"] == "tenant_suspended"
    assert verify.status_code == 403 and verify.json()["detail"] == "tenant_suspended"
    assert world.client.get(f"/v1/environments/{ids['env']}/state-backend",
                            headers=world.headers("a", "builder")).status_code == 200


def test_roles(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    url = f"/v1/environments/{ids['env']}/state-backend"
    assert world.client.get(url, headers=world.headers("a", "viewer")).status_code == 403
    assert world.client.get(url, headers=world.headers("a", "builder")).status_code == 200
    denied = _put(world, ids, role="builder")
    assert denied.status_code == 403 and denied.json()["detail"] == "insufficient_role"
    verify = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a", "builder"))
    assert verify.status_code == 403 and verify.json()["detail"] == "insufficient_role"


def test_secret_looking_key_or_value_is_422_and_not_echoed(world) -> None:
    ids = _setup(world)
    key = _put(world, ids, config={"bucket": "tenant-state", "password": PLACEHOLDER})
    assert key.status_code == 422 and PLACEHOLDER not in key.text
    value = _put(world, ids, config={"bucket": "password=" + PLACEHOLDER})
    assert value.status_code == 422 and PLACEHOLDER not in value.text


def test_unknown_config_key_is_422(world) -> None:
    ids = _setup(world)
    resp = _put(world, ids, config={"bucket": "tenant-state", "color": "blue"})
    assert resp.status_code == 422


def test_platform_managed_refused_outside_dev_mode(world, monkeypatch) -> None:
    monkeypatch.delenv("DPE_DEV_MODE", raising=False)
    ids = _setup(world)
    refused = _put(world, ids, strategy="platform_managed", config={})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "strategy_not_allowed"
    monkeypatch.setenv("DPE_DEV_MODE", "true")
    assert _put(world, ids, strategy="platform_managed", config={}).status_code == 200


def test_platform_managed_allowed_for_poc_tenant(world, monkeypatch) -> None:
    monkeypatch.delenv("DPE_DEV_MODE", raising=False)
    world.add_tenant("poc", {"poc": True})
    ids = _setup(world, "poc")
    assert _put(world, ids, tenant="poc", strategy="platform_managed", config={}).status_code == 200


def test_account_differing_from_environment_account_is_409(world) -> None:
    ids = _setup(world)
    resp = _put(world, ids, account_id="some-other-account")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "account_mismatch"


def test_environment_without_bound_account_is_409(world) -> None:
    ids = _setup(world)
    h = world.headers("a")
    project = world.client.post("/v1/projects", json={"name": "q"}, headers=h).json()
    env = world.client.post("/v1/environments", json={"name": "x", "project_id": project["id"]}, headers=h).json()
    resp = world.client.put(f"/v1/environments/{env['id']}/state-backend", headers=h, json={
        "strategy": "tenant_account", "account_id": ids["account"], "config": CONFIG})
    assert resp.status_code == 409


def test_in_process_verifier_all_pass_activates(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    _inprocess(world, FakeStorage())
    resp = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "active" and body["access"]["ok"] and body["lock"]["ok"] and body["encryption"]["ok"]
    got = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=world.headers("a", "builder"))
    assert got.json()["status"] == "active" and got.json()["verified_at"] is not None


@pytest.mark.parametrize("failing", ["access", "lock", "encryption"])
def test_in_process_verifier_one_failure_fails_backend(world, failing) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    _inprocess(world, FakeStorage(**{failing: False}))
    resp = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed" and body[failing]["ok"] is False
    got = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=world.headers("a", "builder"))
    assert got.json()["status"] == "failed"


def test_verify_messages_are_scrubbed(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    _inprocess(world, FakeStorage(message="denied password=" + PLACEHOLDER))
    resp = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert resp.json()["status"] == "failed" and PLACEHOLDER not in resp.text


def test_in_process_verifier_refuses_platform_managed_outside_dev_mode(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_DEV_MODE", "true")
    ids = _setup(world)
    backend = _put(world, ids, strategy="platform_managed", config={}).json()
    monkeypatch.delenv("DPE_DEV_MODE")
    _inprocess(world, FakeStorage())
    resp = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert resp.status_code == 422 and resp.json()["detail"]["code"] == "strategy_not_allowed"


def test_default_verifier_defers_with_202_and_audit(world) -> None:
    ids = _setup(world)
    backend = _put(world, ids).json()
    resp = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert resp.status_code == 202 and resp.json()["status"] == "pending"
    events = [e.action for e in world.repo.for_tenant(_ctx(world)).audit.list("state_backend", backend["id"])]
    assert "state_backend.verify_requested" in events


def test_deferred_connection_verifier_returns_202_pending_with_audit(world) -> None:
    ids = _setup(world)
    h = world.headers("a")
    world.client.app.dependency_overrides[get_connection_verifier] = lambda: DeferredConnectionVerifier()
    conn = world.client.post(f"/v1/connections/{ids['connection']}/verify", headers=h)
    assert conn.status_code == 202 and conn.json()["status"] == "pending"
    account = world.client.post(f"/v1/accounts/{ids['account']}/verify", headers=h)
    assert account.status_code == 202 and account.json()["status"] == "pending"
    actions = [e.action for e in world.repo.for_tenant(_ctx(world)).audit.list()]
    assert "connection.verify_requested" in actions and "account.verify_requested" in actions


def _ctx(world):
    from dpe.tenancy import Role, TenantContext

    return TenantContext(world.tenant_ids["a"], "a-admin", Role.admin, TenantStatus.active)
