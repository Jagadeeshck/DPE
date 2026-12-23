from __future__ import annotations

import io
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from access_fakes import BACKEND, FakeNotifier, b64, build_plugin, raw_public, zip_dir
from access_world import World
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext
from dpe_api.access.service import AccessService, system_ctx


def test_catalog_lists_snowflake_with_data_owner(world: World) -> None:
    world.configure(data_owner="a-owner")
    items = world.client.get("/v1/connectors", headers=world.headers("a", "viewer")).json()
    snowflake = next(i for i in items if i["platform_id"] == "snowflake")
    assert snowflake["capabilities"]["access_modes"] == ["read", "write"]
    assert snowflake["data_owner"] == "a-owner"
    other = world.client.get("/v1/connectors", headers=world.headers("b", "viewer")).json()
    assert next(i for i in other if i["platform_id"] == "snowflake")["data_owner"] is None


def test_full_flow_grant_registers_resource_and_revoke_restores_platform(world: World) -> None:
    secret = world.configure()
    before = world.platform.snapshot()
    request_id, grant_id = world.active_grant()
    assert world.platform.last_secret == secret
    grant = world.client.get("/v1/access-grants", headers=world.headers("a", "viewer")).json()[0]
    assert grant["id"] == grant_id and grant["state"] == "active" and grant["resource_id"]
    tenant_repo = world.repo.for_tenant(_ctx(world, "a"))
    resources = tenant_repo.platform_resources.list("external_platform")
    assert [r.id for r in resources] == [grant["resource_id"]]
    assert world.platform.snapshot() != before
    resp = world.client.post(f"/v1/access-requests/{request_id}/revoke", headers=world.headers("a", "builder"))
    assert resp.status_code == 200 and resp.json()["state"] == "active"  # marked only, the worker acts next
    assert world.platform.snapshot() != before
    world.tick()
    assert world.get_request(request_id)["state"] == "revoked"
    assert world.platform.snapshot() == before
    assert world.client.get("/v1/access-grants?state=revoked", headers=world.headers("a")).json()[0]["id"] == grant_id


def test_request_view_has_preview_policy_results_and_approvals(world: World) -> None:
    world.configure()
    body = world.submit().json()
    assert body["state"] == "pending_approval" and body["requested_by"] == "a-builder"
    assert any(s.startswith("GRANT SELECT") for s in body["plan_preview"])
    assert not any("INSERT" in s for s in body["plan_preview"])
    rules = {r["rule_id"]: r for r in body["policy_results"]}
    assert rules["ACCESS_WRITE_PRODUCTION"]["passed"] and rules["ACCESS_INTEGRATION_MISSING"]["passed"]
    world.approve(body["id"])
    approvals = world.get_request(body["id"])["approvals"]
    assert [(a["approver"], a["kind"], a["decision"]) for a in approvals] == [("a-approver", "tenant_approver",
                                                                               "approved")]


def test_submission_without_integration_warns_and_grant_waits_for_the_integration(world: World) -> None:
    body = world.submit().json()
    assert body["plan_preview"] is None
    rules = {r["rule_id"]: r for r in body["policy_results"]}
    assert not rules["ACCESS_INTEGRATION_MISSING"]["passed"]
    world.approve(body["id"])
    assert world.get_request(body["id"])["state"] == "approved"
    world.configure()
    _run_grant_job(world, body["id"])
    assert world.get_request(body["id"])["state"] == "active"


def test_data_owner_and_tenant_approver_are_both_required(world: World) -> None:
    world.configure(data_owner="a-owner")
    request_id = world.submit().json()["id"]
    assert world.approve(request_id).json()["state"] == "pending_approval"
    assert world.platform.executed == []
    resp = world.approve(request_id, role="owner")
    assert resp.status_code == 200 and resp.json()["state"] == "approved"
    final = world.get_request(request_id)
    assert final["state"] == "active"
    kinds = {(a["kind"], a["approver"]) for a in final["approvals"]}
    assert kinds == {("tenant_approver", "a-approver"), ("data_owner", "a-owner")}


def test_data_owner_rejection_ends_the_request(world: World) -> None:
    world.configure(data_owner="a-owner")
    request_id = world.submit().json()["id"]
    world.approve(request_id)
    resp = world.client.post(f"/v1/access-requests/{request_id}/reject", headers=world.headers("a", "owner"),
                             json={"comment": "not for this team"})
    assert resp.status_code == 200 and resp.json()["state"] == "rejected"
    assert resp.json()["reason"] == "not for this team"
    assert world.platform.executed == [] and world.client.get(
        "/v1/access-grants", headers=world.headers("a")).json() == []


def test_requester_cannot_approve_or_reject_even_as_approver(world: World) -> None:
    world.configure()
    request_id = world.submit(role="approver").json()["id"]
    assert world.approve(request_id, role="approver").status_code == 403
    resp = world.client.post(f"/v1/access-requests/{request_id}/reject", headers=world.headers("a", "approver"))
    assert resp.status_code == 403 and resp.json()["detail"]["code"] == "separation_of_duties"
    assert world.get_request(request_id)["state"] == "pending_approval"


def test_viewer_and_builder_cannot_approve(world: World) -> None:
    world.configure()
    request_id = world.submit().json()["id"]
    assert world.approve(request_id, role="viewer").status_code == 403
    assert world.approve(request_id, role="builder").status_code == 403
    assert world.get_request(request_id)["approvals"] == []


def test_second_approval_of_the_same_kind_is_409(world: World) -> None:
    world.configure(data_owner="a-owner")
    request_id = world.submit().json()["id"]
    assert world.approve(request_id).status_code == 200
    resp = world.approve(request_id, role="approver2")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "already_decided"


def test_decision_after_the_request_is_decided_is_409(world: World) -> None:
    world.configure()
    request_id, _ = world.active_grant()
    resp = world.approve(request_id, role="approver2")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "invalid_state"


def test_rejection_notifies_requester_with_reason_and_creates_no_permission(world: World) -> None:
    world.configure()
    world.add_channel()
    before = world.platform.snapshot()
    request_id = world.submit().json()["id"]
    resp = world.client.post(f"/v1/access-requests/{request_id}/reject", headers=world.headers("a", "approver"),
                             json={"comment": "scope too wide"})
    assert resp.status_code == 200 and resp.json()["state"] == "rejected"
    [sent] = world.sender.sent
    assert sent["message"]["event"] == "access_request.rejected"
    assert sent["message"]["requested_by"] == "a-builder" and sent["message"]["reason"] == "scope too wide"
    assert world.platform.snapshot() == before and world.platform.executed == []
    assert world.client.get("/v1/access-grants", headers=world.headers("a")).json() == []


def test_production_write_is_blocked_at_submission_by_default(world: World) -> None:
    world.configure(production=True)
    resp = world.submit(mode="write")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "policy_blocking" and detail["rule_id"] == "ACCESS_WRITE_PRODUCTION"
    assert world.client.get("/v1/access-requests", headers=world.headers("a")).json() == []
    assert world.platform.executed == []
    assert world.submit(mode="read").status_code == 201


def test_production_write_is_accepted_when_the_policy_allows_it(world: World) -> None:
    world.configure(production=True)
    world.write_policy.allow = True
    request_id, _ = world.active_grant(mode="write")
    grant = world.client.get("/v1/access-grants", headers=world.headers("a")).json()[0]
    assert grant["granted_mode"] == "write"
    assert any(p == "INSERT" for p, _ in world.platform.privileges_of(grant["role_name"]))
    assert world.get_request(request_id)["state"] == "active"


def test_read_grant_has_only_read_privileges(world: World) -> None:
    world.configure()
    world.active_grant(mode="read")
    role = world.client.get("/v1/access-grants", headers=world.headers("a")).json()[0]["role_name"]
    privileges = {p for p, _ in world.platform.privileges_of(role)}
    assert privileges == {"USAGE", "SELECT"}


def test_connector_unavailable_returns_request_to_approved_then_retry_succeeds(world: World) -> None:
    world.configure(with_secret=False)
    request_id = world.submit().json()["id"]
    world.approve(request_id)
    assert world.get_request(request_id)["state"] == "approved"
    assert world.platform.executed == []
    actions = [e.action for e in world.repo.for_tenant(_ctx(world, "a")).audit.list()]
    assert "access_request.grant_unavailable" in actions
    world.backend.add(world.secret_ref("a")["name"])
    _run_grant_job(world, request_id)
    assert world.get_request(request_id)["state"] == "active"


def test_invalid_inputs_are_422(world: World) -> None:
    world.configure()
    assert world.submit(duration="P1M").status_code == 422
    assert world.submit(duration="P0D").status_code == 422
    assert world.submit(duration="soon").status_code == 422
    assert world.submit(scope={}).status_code == 422
    assert world.submit(scope={"tables": [["only", "two"]]}).status_code == 422
    assert world.submit(mode="admin").status_code == 422
    assert world.submit(platform_id="oracle").status_code == 422
    assert world.client.get("/v1/access-requests?state=bogus", headers=world.headers("a")).status_code == 422


def test_viewer_cannot_submit(world: World) -> None:
    world.configure()
    assert world.submit(role="viewer").status_code == 403


def test_revoke_by_requester_and_by_approver_but_not_by_others(world: World) -> None:
    world.configure()
    before = world.platform.snapshot()
    request_id, _ = world.active_grant()
    assert world.client.post(f"/v1/access-requests/{request_id}/revoke",
                             headers=world.headers("a", "viewer")).status_code == 403
    assert world.client.post(f"/v1/access-requests/{request_id}/revoke",
                             headers=world.headers("a", "builder")).status_code == 200
    assert world.platform.snapshot() != before
    world.tick()
    assert world.platform.snapshot() == before
    again = world.client.post(f"/v1/access-requests/{request_id}/revoke", headers=world.headers("a", "builder"))
    assert again.status_code == 409
    other_id, _ = world.active_grant()
    assert world.client.post(f"/v1/access-requests/{other_id}/revoke",
                             headers=world.headers("a", "approver")).status_code == 200
    world.tick()
    assert world.platform.snapshot() == before


def test_revoke_when_connector_unavailable_keeps_the_grant(world: World) -> None:
    world.configure()
    request_id, _ = world.active_grant()
    world.backend.values.clear()
    resp = world.client.post(f"/v1/access-requests/{request_id}/revoke", headers=world.headers("a", "builder"))
    assert resp.status_code == 200 and resp.json()["state"] == "active"
    world.tick()  # the worker cannot use the credential: the grant stays active and the failure is audited
    assert world.get_request(request_id)["state"] == "active"
    tenant_repo = world.repo.for_tenant(_ctx(world, "a"))
    assert "access_grant.revoke_failed" in [e.action for e in tenant_repo.audit.list()]


def test_review_needs_a_due_grant_and_an_approver(world: World) -> None:
    world.configure()
    request_id, grant_id = world.active_grant()
    assert world.client.post(f"/v1/access-grants/{grant_id}/review", headers=world.headers("a")).status_code == 409
    assert world.client.post(f"/v1/access-grants/{grant_id}/review",
                             headers=world.headers("a", "builder")).status_code == 403


def test_integration_validation(world: World) -> None:
    ref = world.secret_ref("a")
    put = lambda body: world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"),  # noqa
                                        json=body)
    assert put({"admin_ref": ref, "config": {"account": "x", "admin_user": "u", "password": "hunter2hunter2"}}
               ).status_code == 422
    assert put({"admin_ref": ref, "config": {"account": "x"}}).status_code == 422
    assert put({"admin_ref": ref, "config": {"account": "x", "admin_user": "u", "production": "yes"}}
               ).status_code == 422
    assert put({"admin_ref": ref, "config": {"account": "x", "admin_user": "u", "data_owner": 7}}).status_code == 422
    assert world.client.put("/v1/integrations/connectors/oracle", headers=world.headers("a"),
                            json={"admin_ref": ref}).status_code == 404
    assert world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a", "approver"),
                            json={"admin_ref": ref, "config": {"account": "x", "admin_user": "u"}}).status_code == 403


# -- plugins ---------------------------------------------------------------------------------------------------------


def _install(world: World, package: bytes, signature: bytes, tenant: str = "a", role: str = "admin"):
    return world.client.post("/v1/connector-plugins", headers=world.headers(tenant, role),
                             json={"package_b64": b64(package), "signature_b64": b64(signature)})


def _signed_plugin(world: World, root: Path, **overrides):
    key = Ed25519PrivateKey.generate()
    world.trusted_keys = {"k1": raw_public(key)}
    return build_plugin(root, key, **overrides), key


def test_plugin_install_accepts_a_valid_signed_package(world: World, tmp_path: Path) -> None:
    pkg, _ = _signed_plugin(world, tmp_path)
    resp = _install(world, zip_dir(pkg), (pkg / "manifest.json.sig").read_bytes())
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert (body["id"], body["platform_id"], body["version"], body["signature_valid"]) == (
        "demo-plugin", "demo", "1.2.3", True)
    actions = [e.action for e in world.repo.for_tenant(_ctx(world, "a")).audit.list()]
    assert "connector_plugin.installed" in actions
    again = _install(world, zip_dir(pkg), (pkg / "manifest.json.sig").read_bytes())
    assert again.status_code == 201 and again.json()["id"] == body["id"]


def test_plugin_install_rejects_with_the_failed_check_named(world: World, tmp_path: Path) -> None:
    pkg, key = _signed_plugin(world, tmp_path / "ok")
    package, signature = zip_dir(pkg), (pkg / "manifest.json.sig").read_bytes()
    bad_signature = b'{"key_id": "k1", "signature": "' + b64(b"\x00" * 64).encode() + b'"}'
    cases = {
        "signature": _install(world, package, bad_signature),
        "hash": _install(world, zip_dir(pkg, {"extra.py": b"print('changed')"}), signature),
        "path_traversal": _install(world, zip_dir(pkg, {"../evil.py": b"x"}), signature),
        "package": _install(world, b"not a zip", signature),
    }
    for check, resp in cases.items():
        assert resp.status_code == 422, (check, resp.text)
        detail = resp.json()["detail"]
        assert detail["code"] == "plugin_rejected" and detail["check"] == check, detail
    forbidden = _signed_plugin(world, tmp_path / "forbidden", permissions=["filesystem:/etc"])
    resp = _install(world, zip_dir(forbidden[0]), (forbidden[0] / "manifest.json.sig").read_bytes())
    assert resp.status_code == 422 and resp.json()["detail"]["check"] == "permissions"
    assert world.repo.for_tenant(_ctx(world, "a")).connector_plugins.list() == []


def test_plugin_install_rejects_an_untrusted_key_by_default(world: World, tmp_path: Path) -> None:
    pkg, _ = _signed_plugin(world, tmp_path)
    world.trusted_keys = {}
    resp = _install(world, zip_dir(pkg), (pkg / "manifest.json.sig").read_bytes())
    assert resp.status_code == 422 and resp.json()["detail"]["check"] == "signature"


def test_plugin_install_is_admin_only_and_checks_the_body_tenant(world: World, tmp_path: Path) -> None:
    pkg, _ = _signed_plugin(world, tmp_path)
    package, signature = zip_dir(pkg), (pkg / "manifest.json.sig").read_bytes()
    assert _install(world, package, signature, role="approver").status_code == 403
    resp = world.client.post("/v1/connector-plugins", headers=world.headers("a"), json={
        "package_b64": b64(package), "signature_b64": b64(signature), "tenant_id": world.tenant_ids["b"]})
    assert resp.status_code == 403
    assert _install(world, b"bad", signature).status_code == 422


def test_plugin_zip_with_a_symlink_is_rejected(world: World, tmp_path: Path) -> None:
    pkg, _ = _signed_plugin(world, tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("link.py")
        info.external_attr = (0o120777 << 16)
        archive.writestr(info, "/etc/passwd")
    resp = _install(world, buffer.getvalue(), (pkg / "manifest.json.sig").read_bytes())
    assert resp.status_code == 422 and resp.json()["detail"]["check"] == "path_traversal"


# -- helpers ---------------------------------------------------------------------------------------------------------


def _ctx(world: World, tenant: str) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)


def _run_grant_job(world: World, request_id: str) -> None:
    ctx = _ctx(world, "a")
    service = AccessService(world.repo, world.provider, SecretResolver({BACKEND: world.backend}), Redactor(),
                            world.write_policy, FakeNotifier(), world.clock)
    service.run_grant(system_ctx(ctx.tenant_id, ctx.tenant_status), request_id)
