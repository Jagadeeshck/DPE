from __future__ import annotations

from auth_world import aw  # noqa: F401
from idp import Idp


def test_realm_crud_order_and_internal_realm_protection(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="admin")
    h = aw.bearer(aw.full_login("ta", user.username, password))
    c = aw.client
    listed = c.get("/v1/auth/realms", headers=h).json()["items"]
    internal = next(r for r in listed if r["internal"])
    assert internal["name"] == "dpe-native" and internal["config"]["audience"] == f"dpe-tenant-{aw.tenant_ids['ta']}"
    assert c.put(f"/v1/auth/realms/{internal['id']}", json={"enabled": False}, headers=h).status_code == 409
    assert c.delete(f"/v1/auth/realms/{internal['id']}", headers=h).status_code == 409
    idp = Idp()
    one = c.post("/v1/auth/realms", headers=h, json={"type": "oidc", "name": "corp", "config": {
        "issuer": idp.issuer, "audience": "aud-1"}}).json()
    two = c.post("/v1/auth/realms", headers=h, json={"type": "jwt", "name": "ci", "config": {
        "issuer": idp.issuer, "audience": "aud-2", "sub_pattern": "svc-*", "keys": [idp.jwk]}}).json()
    assert c.post("/v1/auth/realms", headers=h, json={"type": "native", "name": "CORP"}).status_code == 409  # name
    order = [two["id"], one["id"], internal["id"]]
    reordered = c.put("/v1/auth/realms/order", json={"ids": order}, headers=h).json()["items"]
    assert [r["id"] for r in reordered][:3] == order
    renamed = c.put(f"/v1/auth/realms/{one['id']}", json={"name": "corp-2", "enabled": False}, headers=h).json()
    assert renamed["name"] == "corp-2" and renamed["enabled"] is False
    assert c.delete(f"/v1/auth/realms/{two['id']}", headers=h).status_code == 204
    assert c.delete(f"/v1/auth/realms/{two['id']}", headers=h).status_code == 404
    actions = [e.action for e in aw.tctx("ta").audit.list()]
    assert {"auth_realm.created", "auth_realm.updated", "auth_realm.deleted", "auth_realm.reordered"} <= set(actions)


def test_role_mapping_crud_and_preview(aw):
    h, c = aw.headers("a"), aw.client
    made = c.post("/v1/auth/role-mappings", headers=h, json={
        "name": "ops", "roles": ["builder"], "rules": {"field": {"name": "claims.groups", "any_of": ["ops"]}}})
    assert made.status_code == 201
    c.post("/v1/auth/role-mappings", headers=h, json={
        "name": "admins", "roles": ["admin"], "rules": {"all": [{"field": {"name": "realm", "equals": "corp"}},
                                                               {"field": {"name": "email", "glob": "*@corp.test"}},
                                                               {"except": {"field": {"name": "username", "equals": "bob"}}}]}})
    both = c.post("/v1/auth/role-mappings/preview", headers=h, json={
        "realm": "corp", "email": "al@corp.test", "username": "al", "claims": {"groups": ["ops"]}}).json()
    assert both == {"role": "admin", "matched": ["ops", "admins"]}
    excluded = c.post("/v1/auth/role-mappings/preview", headers=h, json={
        "realm": "corp", "email": "bob@corp.test", "username": "bob", "claims": {"groups": ["ops"]}}).json()
    assert excluded == {"role": "builder", "matched": ["ops"]}
    assert c.post("/v1/auth/role-mappings/preview", headers=h, json={}).json() == {"role": None, "matched": []}
    mapping_id = made.json()["id"]
    assert c.put(f"/v1/auth/role-mappings/{mapping_id}", headers=h, json={"enabled": False}).json()["enabled"] is False
    assert c.post("/v1/auth/role-mappings", headers=h, json={"name": "ops", "roles": ["viewer"]}).status_code == 409
    assert c.post("/v1/auth/role-mappings", headers=h, json={"name": "bad", "roles": ["root"]}).status_code == 422
    assert c.delete(f"/v1/auth/role-mappings/{mapping_id}", headers=h).status_code == 204
    assert c.delete(f"/v1/auth/role-mappings/{mapping_id}", headers=h).status_code == 404


def test_user_routes_create_update_unlock_delete(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    c = aw.client
    made = c.post("/v1/auth/users", headers=h, json={"username": "casey", "email": "casey@x.test", "role": "builder"})
    assert made.status_code == 201
    body = made.json()
    one_time = body["one_time_password"]
    assert body["role"] == "builder" and body["must_change_password"] is True and "password_hash" not in body
    assert c.post("/v1/auth/users", headers=h, json={"username": "CASEY"}).status_code == 409
    assert c.post("/v1/auth/users", headers=h, json={"username": "weak", "password": "short"}).status_code == 422
    first = aw.login("ta", "casey", one_time).json()
    assert first == {"step": "password_change_required"}
    listed = c.get("/v1/auth/users", headers=h).json()["items"]
    assert {u["username"] for u in listed} >= {"casey", admin.username}
    assert all("password" not in str(u).lower().replace("must_change_password", "") for u in listed)
    reset = c.put(f"/v1/auth/users/{body['id']}", headers=h, json={"reset_password": True, "role": "viewer"}).json()
    assert reset["one_time_password"] != one_time and reset["role"] == "viewer"
    assert aw.login("ta", "casey", one_time).status_code == 401
    disabled = c.put(f"/v1/auth/users/{body['id']}", headers=h, json={"status": "disabled"}).json()
    assert disabled["status"] == "disabled"
    assert aw.login("ta", "casey", reset["one_time_password"]).status_code == 401
    assert c.post(f"/v1/auth/users/{body['id']}/unlock", headers=h).status_code == 200
    assert c.delete(f"/v1/auth/users/{body['id']}", headers=h).status_code == 204
    assert not [m for m in aw.tctx("ta").role_mappings.list() if m.name == "local:casey"]
    actions = {e.action for e in aw.tctx("ta").audit.list()}
    assert {"local_user.created", "local_user.status_changed", "auth.password_reset", "local_user.unlocked",
            "role_mapping.created"} <= actions
