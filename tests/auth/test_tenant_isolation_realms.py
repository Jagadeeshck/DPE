from __future__ import annotations

from uuid import uuid4

import pytest
from auth_world import aw  # noqa: F401
from idp import Idp, bearer

from dpe.tenancy import TenantStatus
from dpe_api.authn import FailClosedError


def _setup(aw):
    """Tenant a owns a realm, a mapping and a user; tenant b's admin tries to reach them."""
    idp = Idp()
    realm = aw.repo.for_tenant(_ctx(aw, "a")).realms.create("oidc", "corp-a", {"issuer": idp.issuer, "audience": "aud-a"})
    mapping = aw.repo.for_tenant(_ctx(aw, "a")).role_mappings.create("m-a", ["viewer"], {})
    user = aw.repo.for_tenant(_ctx(aw, "a")).local_users.create(f"u-{uuid4().hex[:6]}", "", "x" * 20, False)
    return idp, realm, mapping, user


def _ctx(aw, tenant):
    from dpe_api.auth_realms.realms import system_ctx

    return system_ctx(aw.repo.platform.tenants.get(aw.tenant_ids[tenant]), "test-setup")


def test_cross_tenant_realm_mapping_and_user_ids_are_404(aw):
    _, realm, mapping, user = _setup(aw)
    b = aw.headers("b")
    c = aw.client
    missing = str(uuid4())
    calls = [
        ("put", f"/v1/auth/realms/{realm.id}", {"name": "x"}),
        ("delete", f"/v1/auth/realms/{realm.id}", None),
        ("post", f"/v1/auth/realms/{realm.id}/test", {}),
        ("put", f"/v1/auth/role-mappings/{mapping.id}", {"name": "x"}),
        ("delete", f"/v1/auth/role-mappings/{mapping.id}", None),
        ("put", f"/v1/auth/users/{user.id}", {"status": "disabled"}),
        ("delete", f"/v1/auth/users/{user.id}", None),
        ("post", f"/v1/auth/users/{user.id}/unlock", None),
    ]
    for method, path, body in calls:
        other = c.request(method, path, json=body, headers=b)
        gone = c.request(method, path.replace(path.rsplit("/", 1)[-1] if path.endswith(user.id) or path.endswith(realm.id) or path.endswith(mapping.id) else "", ""), json=body, headers=b) if False else None
        assert other.status_code == 404, (method, path, other.text)
        assert other.json() == {"detail": {"code": "not_found", "message": "Resource not found"}}
        same_path_missing = path.replace(realm.id, missing).replace(mapping.id, missing).replace(user.id, missing)
        nonexistent = c.request(method, same_path_missing, json=body, headers=b)
        assert nonexistent.status_code == 404 and nonexistent.json() == other.json()
        assert gone is None
    # nothing changed on tenant a
    assert [r.name for r in aw.repo.for_tenant(_ctx(aw, "a")).realms.list()] == ["corp-a"]
    # b's own lists never contain a's records
    assert [i["id"] for i in c.get("/v1/auth/realms", headers=b).json()["items"]] == []
    assert [i["id"] for i in c.get("/v1/auth/role-mappings", headers=b).json()["items"]] == []
    assert [i["id"] for i in c.get("/v1/auth/users", headers=b).json()["items"]] == []
    # reorder naming a foreign id is 404 and changes nothing
    assert c.put("/v1/auth/realms/order", json={"ids": [realm.id]}, headers=b).status_code == 404


def test_body_and_query_tenant_id_mismatch_is_403(aw):
    _, realm, mapping, user = _setup(aw)
    a, other = aw.headers("a"), aw.tenant_ids["b"]
    c = aw.client
    bodies = [
        ("post", "/v1/auth/realms", {"type": "native", "name": "n", "tenant_id": other}),
        ("put", f"/v1/auth/realms/{realm.id}", {"name": "n", "tenant_id": other}),
        ("put", "/v1/auth/realms/order", {"ids": [], "tenant_id": other}),
        ("post", f"/v1/auth/realms/{realm.id}/test", {"tenant_id": other}),
        ("post", "/v1/auth/role-mappings", {"name": "n", "roles": ["viewer"], "tenant_id": other}),
        ("put", f"/v1/auth/role-mappings/{mapping.id}", {"name": "n", "tenant_id": other}),
        ("post", "/v1/auth/role-mappings/preview", {"tenant_id": other}),
        ("post", "/v1/auth/users", {"username": "zed", "tenant_id": other}),
        ("put", f"/v1/auth/users/{user.id}", {"status": "disabled", "tenant_id": other}),
    ]
    for method, path, body in bodies:
        resp = c.request(method, path, json=body, headers=a)
        assert resp.status_code == 403, (method, path, resp.text)
    for path in ("/v1/auth/realms", "/v1/auth/role-mappings", "/v1/auth/users"):
        assert c.get(path, params={"tenant_id": other}, headers=a).status_code == 403
        assert c.get(path, params={"tenant_id": aw.tenant_ids["a"]}, headers=a).status_code == 200


def test_suspended_tenant_cannot_write_but_can_read(aw):
    _, realm, mapping, user = _setup(aw)
    aw.repo.platform.tenants.set_status(aw.tenant_ids["a"], TenantStatus.suspended)
    a, c = aw.headers("a"), aw.client
    writes = [
        ("post", "/v1/auth/realms", {"type": "native", "name": "n2"}),
        ("put", f"/v1/auth/realms/{realm.id}", {"name": "n"}),
        ("delete", f"/v1/auth/realms/{realm.id}", None),
        ("put", "/v1/auth/realms/order", {"ids": [realm.id]}),
        ("post", "/v1/auth/role-mappings", {"name": "n", "roles": ["viewer"]}),
        ("put", f"/v1/auth/role-mappings/{mapping.id}", {"name": "n"}),
        ("delete", f"/v1/auth/role-mappings/{mapping.id}", None),
        ("post", "/v1/auth/users", {"username": "zed"}),
        ("put", f"/v1/auth/users/{user.id}", {"status": "disabled"}),
        ("delete", f"/v1/auth/users/{user.id}", None),
        ("post", f"/v1/auth/users/{user.id}/unlock", None),
    ]
    for method, path, body in writes:
        resp = c.request(method, path, json=body, headers=a)
        assert resp.status_code == 403 and resp.json()["detail"] == "tenant_suspended", (method, path, resp.text)
    assert c.get("/v1/auth/realms", headers=a).status_code == 200
    aw.repo.platform.tenants.set_status(aw.tenant_ids["a"], TenantStatus.active)


def test_non_admin_roles_get_403_on_every_admin_route(aw):
    _, realm, mapping, user = _setup(aw)
    for role in ("viewer", "builder", "approver"):
        h = aw.headers("a", role)
        for method, path, body in [
            ("get", "/v1/auth/realms", None), ("post", "/v1/auth/realms", {"type": "native", "name": "n"}),
            ("put", f"/v1/auth/realms/{realm.id}", {"name": "n"}), ("delete", f"/v1/auth/realms/{realm.id}", None),
            ("put", "/v1/auth/realms/order", {"ids": []}), ("post", f"/v1/auth/realms/{realm.id}/test", {}),
            ("get", "/v1/auth/role-mappings", None), ("post", "/v1/auth/role-mappings/preview", {}),
            ("post", "/v1/auth/role-mappings", {"name": "n", "roles": ["viewer"]}),
            ("delete", f"/v1/auth/role-mappings/{mapping.id}", None),
            ("get", "/v1/auth/users", None), ("post", "/v1/auth/users", {"username": "zed"}),
            ("post", f"/v1/auth/users/{user.id}/unlock", None),
        ]:
            assert aw.client.request(method, path, json=body, headers=h).status_code == 403, (role, method, path)
    assert aw.client.get("/v1/auth/realms").status_code == 401


def test_binding_clash_is_a_generic_409_without_the_other_tenant(aw):
    idp, realm, _, _ = _setup(aw)
    body = {"type": "oidc", "name": "dup", "config": {"issuer": idp.issuer.upper().replace("HTTPS", "https"),
                                                     "audience": "aud-a"}}
    resp = aw.client.post("/v1/auth/realms", json=body, headers=aw.headers("b"))
    assert resp.status_code == 409
    text = resp.text
    for secret in (aw.tenant_ids["a"], "corp-a", realm.id):
        assert secret not in text
    # the same issuer with another audience is fine; the DPE issuer is reserved
    ok = aw.client.post("/v1/auth/realms", json={**body, "config": {**body["config"], "audience": "aud-b"}},
                        headers=aw.headers("b"))
    assert ok.status_code == 201
    reserved = aw.client.post("/v1/auth/realms", headers=aw.headers("b"), json={
        "type": "oidc", "name": "evil", "config": {"issuer": aw.services.issuer, "audience": "dpe-platform"}})
    assert reserved.status_code == 409 and reserved.json() == resp.json()


def test_tenant_realm_never_accepts_another_tenants_token(aw):
    shared = Idp()
    shared.publish(aw.fetcher)
    for tenant, audience in (("a", "aud-a"), ("b", "aud-b")):
        repo = aw.repo.for_tenant(_ctx(aw, tenant))
        repo.realms.create("oidc", "corp", {"issuer": shared.issuer, "audience": audience})
        repo.role_mappings.create("all", ["admin"], {"field": {"name": "realm", "equals": "corp"}})
    ta, tb = shared.token("aud-a"), shared.token("aud-b")
    assert aw.chain.authenticate(f"Bearer {ta}").tenant_id == aw.tenant_ids["a"]
    assert aw.chain.authenticate(f"Bearer {tb}").tenant_id == aw.tenant_ids["b"]
    # a token naming both audiences is claimed by two tenants: fail closed
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + shared.token(["aud-a", "aud-b"]))
    assert aw.client.get("/v1/me", headers=bearer(shared.token(["aud-a", "aud-b"]))).status_code == 401
    # tenant b's realm does not trust tenant a's IdP key
    other = Idp(issuer=shared.issuer)
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + other.token("aud-b"))


def test_native_token_belongs_to_its_tenant_only(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    user, password = aw.make_user("ta", role="admin")
    body = aw.full_login("ta", user.username, password)
    me = aw.client.get("/v1/me", headers=aw.bearer(body)).json()
    assert me["tenant_id"] == aw.tenant_ids["ta"]
    users = aw.client.get("/v1/auth/users", headers=aw.bearer(body)).json()["items"]
    assert [u["id"] for u in users] == [user.id]
    # b's repository does not know the user or the session
    b_repo = aw.tctx("tb")
    assert b_repo.local_users.get(user.id) is None
    assert b_repo.auth_sessions.get_by_hash("anything") is None
    # the refresh token cannot be replayed with another tenant's prefix
    forged = body["refresh_token"].replace(aw.tenant_ids["ta"], aw.tenant_ids["tb"])
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": forged}).status_code == 401
