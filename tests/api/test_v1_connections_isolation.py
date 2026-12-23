from __future__ import annotations
import pytest

SCOPE_ENV = "DPE_TEST_CONN_SECRET"
PLACEHOLDER = "unit-test-placeholder-value"


def _ref(world, tenant: str, backend: str = "aws-secretsmanager") -> dict:
    return {"backend": backend, "name": f"dpe/tenants/{world.tenant_ids[tenant]}/conn", "scope": world.tenant_ids[tenant]}


def _connection(world, tenant: str = "a", **overrides) -> dict:
    body = {"provider_id": "aws", "name": "conn", "secret_ref": _ref(world, tenant), **overrides}
    resp = world.client.post("/v1/connections", json=body, headers=world.headers(tenant))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _active_connection(world, monkeypatch, tenant: str = "a") -> dict:
    from dpe_api.dependencies import get_connection_verifier
    from dpe_api.routes_connections import ConnectionVerifier  # noqa: F401

    class Always:
        def verify_connection(self, connection, ctx) -> bool:
            return True

    world.client.app.dependency_overrides[get_connection_verifier] = lambda: Always()
    conn = _connection(world, tenant)
    resp = world.client.post(f"/v1/connections/{conn['id']}/verify", headers=world.headers(tenant))
    assert resp.json()["status"] == "active"
    return conn


def _account(world, conn: dict, tenant: str = "a", external_id: str = "111122223333"):
    return world.client.post("/v1/accounts", headers=world.headers(tenant), json={
        "provider_id": "aws", "external_id": external_id, "connection_id": conn["id"]})


def _environment(world, tenant: str = "a") -> dict:
    h = world.headers(tenant)
    project = world.client.post("/v1/projects", json={"name": "p"}, headers=h).json()
    return world.client.post("/v1/environments", json={"name": "dev", "project_id": project["id"]},
                             headers=h).json()


def test_cross_tenant_connection_read_and_verify_look_missing(world) -> None:
    conn = _connection(world, "a")
    missing = world.client.get("/v1/connections/nope", headers=world.headers("b"))
    other = world.client.get(f"/v1/connections/{conn['id']}", headers=world.headers("b"))
    assert other.status_code == 404 and other.json() == missing.json()
    verify = world.client.post(f"/v1/connections/{conn['id']}/verify", headers=world.headers("b"))
    assert verify.status_code == 404
    assert world.client.get("/v1/connections", headers=world.headers("b")).json() == []


def test_cross_tenant_account_read_verify_and_create(world, monkeypatch) -> None:
    conn = _active_connection(world, monkeypatch)
    account = _account(world, conn).json()
    assert world.client.post(f"/v1/accounts/{account['id']}/verify", headers=world.headers("b")).status_code == 404
    assert world.client.get("/v1/accounts", headers=world.headers("b")).json() == []
    assert _account(world, conn, tenant="b").status_code == 404


def test_scope_mismatch_is_403(world) -> None:
    body = {"provider_id": "aws", "name": "c", "secret_ref": _ref(world, "b")}
    resp = world.client.post("/v1/connections", json=body, headers=world.headers("a"))
    assert resp.status_code == 403


def test_body_tenant_mismatch_is_403(world) -> None:
    body = {"provider_id": "aws", "name": "c", "secret_ref": _ref(world, "a"), "tenant_id": world.tenant_ids["b"]}
    assert world.client.post("/v1/connections", json=body, headers=world.headers("a")).status_code == 403


def test_raw_value_field_is_422_and_not_echoed(world) -> None:
    ref = {**_ref(world, "a"), "value": PLACEHOLDER}
    resp = world.client.post("/v1/connections", headers=world.headers("a"),
                             json={"provider_id": "aws", "name": "c", "secret_ref": ref})
    assert resp.status_code == 422
    assert PLACEHOLDER not in resp.text
    top = world.client.post("/v1/connections", headers=world.headers("a"), json={
        "provider_id": "aws", "name": "c", "secret_ref": _ref(world, "a"), "password": PLACEHOLDER})
    assert top.status_code == 422
    assert PLACEHOLDER not in top.text


def test_non_admin_cannot_write(world) -> None:
    body = {"provider_id": "aws", "name": "c", "secret_ref": _ref(world, "a")}
    assert world.client.post("/v1/connections", json=body, headers=world.headers("a", "builder")).status_code == 403
    assert world.client.get("/v1/connections", headers=world.headers("a", "viewer")).status_code == 200


def test_suspended_tenant_cannot_write_but_can_read(world) -> None:
    conn = _connection(world, "a")
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], __import__("dpe.tenancy", fromlist=["x"])
                                           .TenantStatus.suspended)
    body = {"provider_id": "aws", "name": "c2", "secret_ref": _ref(world, "a")}
    assert world.client.post("/v1/connections", json=body, headers=world.headers("a")).status_code == 403
    verify = world.client.post(f"/v1/connections/{conn['id']}/verify", headers=world.headers("a"))
    assert verify.status_code == 403
    assert world.client.get("/v1/connections", headers=world.headers("a")).status_code == 200


def test_account_requires_active_connection(world) -> None:
    conn = _connection(world, "a")
    assert _account(world, conn).status_code == 409


def test_default_verifier_env_backend_needs_dev_mode(world, monkeypatch) -> None:
    from dpe_api import dependencies

    monkeypatch.setenv(SCOPE_ENV, PLACEHOLDER)
    monkeypatch.setattr(dependencies, "_secret_resolver", None)
    monkeypatch.delenv("DPE_DEV_MODE", raising=False)
    conn = _connection(world, "a", secret_ref=_ref(world, "a", "env") | {"name": SCOPE_ENV})
    resp = world.client.post(f"/v1/connections/{conn['id']}/verify", headers=world.headers("a"))
    assert resp.json()["status"] == "failed"

    monkeypatch.setattr(dependencies, "_secret_resolver", None)
    monkeypatch.setenv("DPE_DEV_MODE", "true")
    resp = world.client.post(f"/v1/connections/{conn['id']}/verify", headers=world.headers("a"))
    assert resp.json()["status"] == "active"
    assert PLACEHOLDER not in resp.text
    monkeypatch.setattr(dependencies, "_secret_resolver", None)


def test_second_account_on_one_environment_is_409(world, monkeypatch) -> None:
    conn = _active_connection(world, monkeypatch)
    first = _account(world, conn).json()
    second = _account(world, conn, external_id="444455556666").json()
    env = _environment(world)
    h = world.headers("a")
    ok = world.client.put(f"/v1/environments/{env['id']}/account", json={"account_id": first["id"]}, headers=h)
    assert ok.status_code == 200 and ok.json()["account_id"] == first["id"]
    again = world.client.put(f"/v1/environments/{env['id']}/account", json={"account_id": second["id"]}, headers=h)
    assert again.status_code == 409


def test_bind_cross_tenant_environment_or_account_is_404(world, monkeypatch) -> None:
    conn = _active_connection(world, monkeypatch)
    account = _account(world, conn).json()
    env_a = _environment(world, "a")
    env_b = _environment(world, "b")
    hb = world.headers("b")
    assert world.client.put(f"/v1/environments/{env_a['id']}/account", json={"account_id": account["id"]},
                            headers=hb).status_code == 404
    assert world.client.put(f"/v1/environments/{env_b['id']}/account", json={"account_id": account["id"]},
                            headers=hb).status_code == 404


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@pytest.mark.parametrize("route, method, body", [
    ("/v1/connections", "post", {"provider_id": "aws", "name": "conn"}),
    ("/v1/notification-channels", "post", {"kind": "slack", "name": "ops", "config": {}, "events": []}),
    ("/v1/integrations/dataobs", "put", {}),
])
def test_secret_name_outside_the_tenant_namespace_is_a_422(world, route, method, body) -> None:
    own, other = world.tenant_ids["a"], world.tenant_ids["b"]
    names = ["conn", f"dpe/tenants/{other}/conn", f"dpe/{own}/conn", f"dpe/tenants/{own}/../{other}/conn",
             f"dpe/tenants/{own}/", f"arn:aws:secretsmanager:eu-west-1:111111111111:secret:dpe/tenants/{own}/conn"]
    for name in names:
        ref = {"backend": "aws-secretsmanager", "name": name, "scope": own}
        resp = getattr(world.client, method)(route, json={**body, "secret_ref": ref}, headers=world.headers("a"))
        assert resp.status_code == 422, (route, name, resp.text)
        assert resp.json()["detail"]["rule_id"] == "secret_name_not_in_tenant_namespace"
