from __future__ import annotations

import json
import logging
import os
import stat

from auth_world import aw, mem  # noqa: F401

from dpe.tenancy import DEFAULT_TENANT_ID
from dpe_api.auth_realms.bootstrap import FIRST_ADMIN, PLATFORM_ADMIN, bootstrap, run_bootstrap
from dpe_api.auth_realms.realms import INTERNAL_REALM_NAME, system_ctx


def _read_files(paths):
    result = {}
    for path in paths:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
        name = os.path.basename(path).rsplit("-", 2)[0]
        with open(path, encoding="utf-8") as handle:
            result[name] = handle.read().strip()
    return result


def test_bootstrap_creates_the_first_admins_once_and_forces_password_and_totp(mem, capsys, caplog,
                                                                                tmp_path):  # noqa: F811
    mem.services.refresh_ttl = 600
    env = {"DPE_BOOTSTRAP_DIR": str(tmp_path / "boot")}
    with caplog.at_level(logging.DEBUG):
        paths = run_bootstrap(mem.services, env)
    passwords_by_user = _read_files(paths)
    assert set(passwords_by_user) == {FIRST_ADMIN, PLATFORM_ADMIN}
    # the passwords are never printed or logged; only the file paths are
    out = capsys.readouterr()
    assert all(pw not in out.out + out.err + caplog.text for pw in passwords_by_user.values())
    assert all(path in caplog.text for path in paths)
    assert run_bootstrap(mem.services, env) == []  # idempotent: users exist, nothing written again
    assert bootstrap(mem.services) == {}
    default = mem.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    repo = mem.repo.for_tenant(system_ctx(default))
    assert all(u.must_change_password and not u.mfa.totp_enrolled for u in repo.local_users.list())
    assert {r.name for r in repo.realms.list()} >= {INTERNAL_REALM_NAME, "local"}
    assert any(r.config.get("operators") == [PLATFORM_ADMIN] for r in mem.repo.platform.realms.list_platform())
    # first login: change the password, then enrol TOTP before any token exists
    pw = passwords_by_user[FIRST_ADMIN]
    default_slug = default.name
    first = mem.client.post("/v1/auth/login", json={"username": FIRST_ADMIN, "password": pw, "tenant": default_slug})
    assert first.json() == {"step": "password_change_required"}
    new_pw = "a-brand-new-bootstrap-pass"
    step = mem.client.post("/v1/auth/login", json={"username": FIRST_ADMIN, "password": pw, "tenant": default_slug,
                                                  "new_password": new_pw}).json()
    assert step["step"] == "mfa_enrol" and "access_token" not in step
    enrol = mem.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    done = mem.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": mem.totp(enrol["secret"])})
    assert done.json()["step"] == "complete"
    assert mem.client.get("/v1/me", headers=mem.bearer(done.json())).json()["role"] == "admin"


def test_bootstrap_can_write_the_passwords_to_secret_references(mem, monkeypatch, capsys):  # noqa: F811
    writes = []
    original = mem.services.secrets.write
    monkeypatch.setattr(mem.services.secrets, "write", lambda ref, value: (writes.append(ref), original(ref, value)))
    env = {"DPE_BOOTSTRAP_ADMIN_SECRET_REF": "env://DPE_BOOTSTRAP_TEST_SECRET",
           "DPE_BOOTSTRAP_PLATFORM_SECRET_REF": "env://DPE_BOOTSTRAP_TEST_PLATFORM_SECRET"}
    assert run_bootstrap(mem.services, env) == []
    assert capsys.readouterr().out == ""
    assert set(json.loads(mem.backend.values["DPE_BOOTSTRAP_TEST_SECRET"])) == {FIRST_ADMIN}
    assert set(json.loads(mem.backend.values["DPE_BOOTSTRAP_TEST_PLATFORM_SECRET"])) == {PLATFORM_ADMIN}
    scopes = {ref.name: ref.scope for ref in writes}
    assert scopes == {"DPE_BOOTSTRAP_TEST_SECRET": DEFAULT_TENANT_ID, "DPE_BOOTSTRAP_TEST_PLATFORM_SECRET": "platform"}


def test_bootstrap_without_a_destination_creates_nothing_and_prints_nothing(mem, capsys, caplog):  # noqa: F811
    with caplog.at_level(logging.DEBUG):
        assert run_bootstrap(mem.services, {}) == []
    assert capsys.readouterr().out == ""
    assert "DPE_BOOTSTRAP_DIR" in caplog.text
    default = mem.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    assert mem.repo.for_tenant(system_ctx(default)).local_users.list() == []


def test_bootstrap_one_time_passwords_expire_after_24_hours(mem, tmp_path):  # noqa: F811
    passwords_by_user = _read_files(run_bootstrap(mem.services, {"DPE_BOOTSTRAP_DIR": str(tmp_path)}))
    default = mem.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    mem.clock.advance(24 * 3600 + 1)
    resp = mem.client.post("/v1/auth/login", json={"username": FIRST_ADMIN, "password": passwords_by_user[FIRST_ADMIN],
                                                   "tenant": default.name})
    assert resp.status_code == 401


def test_platform_login_issues_a_platform_token_that_tenant_routes_refuse(aw):  # noqa: F811
    username, password = aw.ensure_platform_admin()
    step = aw.client.post("/v1/auth/platform/login", json={"username": username, "password": password}).json()
    assert step["step"] == "mfa_enrol"  # operators always use TOTP
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": aw.totp(enrol["secret"])}).json()
    assert done["step"] == "complete" and done["refresh_token"].startswith("rtp.")
    headers = aw.bearer(done)
    assert aw.client.get("/v1/me", headers=headers).status_code == 401  # never accepted by tenant_ctx
    assert aw.client.get("/v1/auth/realms", headers=headers).status_code == 401
    listed = aw.client.get("/v1/auth/platform/realms", headers=headers)
    assert listed.status_code == 200
    created = aw.client.post("/v1/auth/platform/realms", headers=headers, json={
        "type": "jwt", "name": f"ops-{aw.slugs.get('x', 'jwt')}-{len(listed.json()['items'])}-{id(aw)}", "config": {
            "issuer": "https://ops-idp.test.invalid", "audience": f"aud-{id(aw)}", "sub_pattern": "ops-*",
            "jwks_url": "https://ops-idp.test.invalid/keys"}})
    assert created.status_code == 201 and created.json()["config"]["audience"].startswith("aud-")
    default = aw.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    assert any(e.action == "auth_realm.platform_created" for e in aw.repo.for_tenant(system_ctx(default)).audit.list())
    # a tenant token and a static token are not platform credentials
    assert aw.client.get("/v1/auth/platform/realms", headers=aw.headers("a")).status_code == 401
    assert aw.client.get("/v1/auth/platform/realms").status_code == 401
    aw.new_tenant("ta")
    user, tpw = aw.make_user("ta", role="viewer")
    tenant_token = aw.login("ta", user.username, tpw).json()
    assert aw.client.get("/v1/auth/platform/realms", headers=aw.bearer(tenant_token)).status_code == 401
    # the platform refresh token keeps the platform audience
    again = aw.client.post("/v1/auth/refresh", json={"refresh_token": done["refresh_token"]}).json()
    assert aw.client.get("/v1/auth/platform/realms", headers=aw.bearer(again)).status_code == 200
    assert aw.client.get("/v1/me", headers=aw.bearer(again)).status_code == 401


def test_only_listed_operators_can_use_platform_login(aw):
    aw.ensure_platform_admin()
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="admin")
    assert aw.client.post("/v1/auth/platform/login", json={"username": user.username, "password": password}).status_code == 401
    assert aw.client.post("/v1/auth/platform/login", json={"username": "nobody", "password": "pw-pw-pw-pw-pw"}).status_code == 401
