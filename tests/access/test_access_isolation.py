from __future__ import annotations

import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from access_fakes import b64, build_plugin, raw_public, zip_dir
from access_world import World
from dpe.tenancy import Role, TenantContext, TenantStatus

MISSING = "00000000-0000-4000-8000-0000000000ff"


def _suspend(world: World, tenant: str) -> None:
    world.repo.platform.tenants.set_status(world.tenant_ids[tenant], TenantStatus.suspended)


def _post(world: World, path: str, tenant: str, role: str = "admin", **kwargs):
    return world.client.post(path, headers=world.headers(tenant, role), **kwargs)


def test_cross_tenant_reads_are_identical_to_a_missing_id(world: World) -> None:
    world.configure()
    request_id, grant_id = world.active_grant()
    foreign = world.client.get(f"/v1/access-requests/{request_id}", headers=world.headers("b"))
    missing = world.client.get(f"/v1/access-requests/{MISSING}", headers=world.headers("b"))
    assert foreign.status_code == missing.status_code == 404 and foreign.json() == missing.json()


def test_cross_tenant_approve_reject_revoke_and_review_look_like_missing(world: World) -> None:
    world.configure()
    pending = world.submit().json()["id"]
    request_id, grant_id = world.active_grant()
    for action in ("approve", "reject", "revoke"):
        foreign = _post(world, f"/v1/access-requests/{pending}/{action}", "b")
        missing = _post(world, f"/v1/access-requests/{MISSING}/{action}", "b")
        assert foreign.status_code == missing.status_code == 404 and foreign.json() == missing.json(), action
    foreign = _post(world, f"/v1/access-requests/{request_id}/revoke", "b")
    assert foreign.status_code == 404
    review = _post(world, f"/v1/access-grants/{grant_id}/review", "b")
    missing_review = _post(world, f"/v1/access-grants/{MISSING}/review", "b")
    assert review.status_code == missing_review.status_code == 404 and review.json() == missing_review.json()
    assert world.get_request(pending)["state"] == "pending_approval"
    assert world.get_request(request_id)["state"] == "active"


def test_lists_exclude_other_tenants(world: World) -> None:
    world.configure()
    world.active_grant()
    world.submit()
    assert len(world.client.get("/v1/access-requests", headers=world.headers("a")).json()) == 2
    assert world.client.get("/v1/access-requests", headers=world.headers("b")).json() == []
    assert world.client.get("/v1/access-grants", headers=world.headers("b")).json() == []
    assert world.client.get("/v1/access-grants", headers=world.headers("default")).json() == []


def test_body_tenant_id_that_differs_is_403_on_every_write(world: World, tmp_path: Path) -> None:
    world.configure()
    pending = world.submit().json()["id"]
    _, grant_id = world.active_grant()
    other = {"tenant_id": world.tenant_ids["b"]}
    ref = world.secret_ref("a")
    key = Ed25519PrivateKey.generate()
    pkg = build_plugin(tmp_path, key)
    calls = [
        ("post", "/v1/access-requests", {"platform_id": "snowflake", "access_mode": "read",
                                         "scope": {"databases": ["X"]}, "justification": "j", "duration": "P1D",
                                         **other}),
        ("post", f"/v1/access-requests/{pending}/approve", other),
        ("post", f"/v1/access-requests/{pending}/reject", other),
        ("post", f"/v1/access-grants/{grant_id}/review", other),
        ("put", "/v1/integrations/connectors/snowflake", {"admin_ref": ref, "config": {}, **other}),
        ("post", "/v1/connector-plugins", {"package_b64": b64(zip_dir(pkg)), "signature_b64": b64(b"{}"), **other}),
    ]
    for method, path, body in calls:
        resp = getattr(world.client, method)(path, headers=world.headers("a"), json=body)
        assert resp.status_code == 403, (path, resp.status_code, resp.text)
    assert world.get_request(pending)["state"] == "pending_approval"
    query = world.client.get(f"/v1/access-requests?tenant_id={world.tenant_ids['b']}", headers=world.headers("a"))
    assert query.status_code == 403


def test_a_matching_body_tenant_id_is_accepted(world: World) -> None:
    world.configure()
    resp = world.submit(tenant_id=world.tenant_ids["a"])
    assert resp.status_code == 201


def test_suspended_tenant_cannot_write_but_can_read(world: World, tmp_path: Path) -> None:
    world.configure()
    pending = world.submit().json()["id"]
    request_id, grant_id = world.active_grant()
    before = world.platform.snapshot()
    _suspend(world, "a")
    key = Ed25519PrivateKey.generate()
    pkg = build_plugin(tmp_path, key)
    writes = [
        ("post", "/v1/access-requests", {"platform_id": "snowflake", "access_mode": "read",
                                         "scope": {"databases": ["X"]}, "justification": "j", "duration": "P1D"}),
        ("post", f"/v1/access-requests/{pending}/approve", None),
        ("post", f"/v1/access-requests/{pending}/reject", None),
        ("post", f"/v1/access-requests/{request_id}/revoke", None),
        ("post", f"/v1/access-grants/{grant_id}/review", None),
        ("put", "/v1/integrations/connectors/snowflake", {"admin_ref": world.secret_ref("a"), "config": {}}),
        ("post", "/v1/connector-plugins", {"package_b64": b64(zip_dir(pkg)), "signature_b64": b64(b"{}")}),
    ]
    for method, path, body in writes:
        resp = getattr(world.client, method)(path, headers=world.headers("a"), json=body)
        assert resp.status_code == 403 and resp.json()["detail"] == "tenant_suspended", path
    assert world.platform.snapshot() == before
    assert world.client.get("/v1/access-requests", headers=world.headers("a")).status_code == 200
    assert world.client.get("/v1/access-grants", headers=world.headers("a")).status_code == 200
    assert world.client.get("/v1/connectors", headers=world.headers("a")).status_code == 200


def test_admin_ref_of_another_tenant_is_403(world: World) -> None:
    resp = world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"), json={
        "admin_ref": world.secret_ref("b"), "config": {"account": "x", "admin_user": "u"}})
    assert resp.status_code == 403
    assert world.repo.for_tenant(TenantContext(world.tenant_ids["a"], "x", Role.admin)
                                 ).connector_integrations.list() == []


def test_one_tenant_cannot_use_another_tenants_integration(world: World) -> None:
    secret = world.configure("a", data_owner="a-owner")
    request_id = world.submit("b").json()
    assert [r["rule_id"] for r in request_id["policy_results"] if not r["passed"]] == ["ACCESS_INTEGRATION_MISSING"]
    assert world.approve(request_id["id"], "b").status_code == 200
    assert world.get_request(request_id["id"], "b")["state"] == "approved"
    assert world.platform.executed == [] and world.platform.last_secret is None
    owner_b = world.client.post(f"/v1/access-requests/{request_id['id']}/approve", headers=world.headers("b", "owner"))
    assert owner_b.status_code == 403
    assert secret not in json.dumps(world.client.get("/v1/connectors", headers=world.headers("b")).json())


def test_tenant_a_data_owner_has_no_authority_in_tenant_b(world: World) -> None:
    world.configure("a", data_owner="b-owner")
    world.configure("b", data_owner=None)
    request_id = world.submit("b").json()["id"]
    assert world.approve(request_id, "b", role="owner").status_code == 403


def test_rejection_notification_goes_only_to_the_tenants_own_channels(world: World) -> None:
    world.configure("a")
    world.configure("b")
    world.add_channel("a")
    channel_b = world.add_channel("b")
    request_id = world.submit("a").json()["id"]
    resp = _post(world, f"/v1/access-requests/{request_id}/reject", "a", "approver", json={"comment": "no"})
    assert resp.status_code == 200
    assert len(world.sender.sent) == 1 and world.sender.sent[0]["channel"] != channel_b


def test_no_response_or_audit_event_contains_a_secret_value(world: World) -> None:
    secret = world.configure("a", data_owner="a-owner")
    world.add_channel("a")
    seen = [world.client.get("/v1/connectors", headers=world.headers("a")).text]
    request_id = world.submit().json()["id"]
    world.approve(request_id)
    world.approve(request_id, role="owner")
    assert world.get_request(request_id)["state"] == "active"
    seen.append(json.dumps(world.get_request(request_id)))
    seen.append(world.client.get("/v1/access-grants", headers=world.headers("a")).text)
    rejected = world.submit().json()["id"]
    seen.append(_post(world, f"/v1/access-requests/{rejected}/reject", "a", "approver").text)
    seen.append(_post(world, f"/v1/access-requests/{request_id}/revoke", "a", "builder").text)
    audit = world.repo.for_tenant(TenantContext(world.tenant_ids["a"], "x", Role.admin)).audit.list()
    seen.append(json.dumps([e.model_dump(mode="json") for e in audit]))
    notify_secret = world.backend.values[world.secret_ref("a", "notify")["name"]]
    for text in seen:
        assert secret not in text
    assert all(notify_secret not in text for text in seen[:-1])
    assert world.platform.last_secret == secret


def test_plugin_records_are_per_tenant(world: World, tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    world.trusted_keys = {"k1": raw_public(key)}
    pkg = build_plugin(tmp_path, key)
    resp = world.client.post("/v1/connector-plugins", headers=world.headers("a"), json={
        "package_b64": b64(zip_dir(pkg)), "signature_b64": b64((pkg / "manifest.json.sig").read_bytes())})
    assert resp.status_code == 201
    ctx_a = TenantContext(world.tenant_ids["a"], "x", Role.admin)
    ctx_b = TenantContext(world.tenant_ids["b"], "x", Role.admin)
    assert len(world.repo.for_tenant(ctx_a).connector_plugins.list()) == 1
    assert world.repo.for_tenant(ctx_b).connector_plugins.list() == []


def test_admin_ref_outside_the_tenant_namespace_is_a_422(world) -> None:
    own, other = world.tenant_ids["a"], world.tenant_ids["b"]
    for name in ("snowflake-admin", f"dpe/tenants/{other}/snowflake-admin", f"dpe/tenants/{own}/../x"):
        ref = {"backend": "aws-secretsmanager", "name": name, "scope": own}
        resp = world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"),
                                json={"admin_ref": ref, "config": {}})
        assert resp.status_code == 422 and resp.json()["detail"]["rule_id"] == "secret_name_not_in_tenant_namespace"


def test_a_tenant_cannot_name_the_local_file_sign_in_backend(world) -> None:
    own = world.tenant_ids["a"]
    ref = {"backend": "local-file", "name": f"dpe/tenants/{own}/auth/totp/someone", "scope": own}
    resp = world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"),
                            json={"admin_ref": ref, "config": {}})
    assert resp.status_code == 422 and resp.json()["detail"]["rule_id"] == "secret_backend_not_allowed"
