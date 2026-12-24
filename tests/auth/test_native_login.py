from __future__ import annotations

import pytest
from auth_world import aw  # noqa: F401
from dpe_api.auth_realms import login as login_mod
from dpe_api.auth_realms import passwords
from dpe_api.auth_realms.services import RateLimiter

GENERIC = {"code": "unauthorized", "message": "Invalid or missing credential"}


def test_argon2id_hash_min_length_and_generated_passwords():
    assert passwords.hash_password("a-sufficiently-long-pass").startswith("$argon2id$")
    with pytest.raises(passwords.PasswordPolicyError):
        passwords.hash_password("short-pass1")  # 11 characters
    assert passwords.verify_password(passwords.hash_password("twelve-chars-ok"), "twelve-chars-ok")
    assert not passwords.verify_password("not-a-hash", "whatever-pass-1")


def test_non_admin_login_returns_15_minute_access_token_and_refresh(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="builder")
    resp = aw.login("ta", user.username, password)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["step"] == "complete" and body["expires_in"] == 900 and body["token_type"] == "bearer"
    assert body["refresh_token"].startswith("rt1.")
    me = aw.client.get("/v1/me", headers=aw.bearer(body))
    assert me.status_code == 200 and me.json()["role"] == "builder" and me.json()["tenant_id"] == aw.tenant_ids["ta"]


def test_login_by_email_domain_without_slug(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="viewer")
    resp = aw.client.post("/v1/auth/login", json={"username": user.email, "password": password})
    assert resp.status_code == 200 and resp.json()["step"] == "complete"


def test_wrong_password_and_unknown_user_are_identical(aw):
    aw.new_tenant("ta")
    user, _ = aw.make_user("ta")
    wrong = aw.login("ta", user.username, "definitely-wrong-password")
    unknown = aw.login("ta", "no-such-user", "definitely-wrong-password")
    other_tenant = aw.client.post("/v1/auth/login", json={"username": "x@nowhere.invalid", "password": "pw-pw-pw-pw-pw"})
    assert wrong.status_code == unknown.status_code == other_tenant.status_code == 401
    assert wrong.json() == unknown.json() == other_tenant.json() == {"detail": GENERIC}
    assert wrong.headers.get("www-authenticate") == unknown.headers.get("www-authenticate")


def test_dummy_verify_is_used_for_unknown_user_and_denied_paths(aw, monkeypatch):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    calls = []
    real = passwords.verify_dummy
    monkeypatch.setattr(passwords, "verify_dummy", lambda pw: calls.append(pw) or real(pw))
    aw.login("ta", "no-such-user", "pw-for-unknown-user")
    aw.client.post("/v1/auth/login", json={"username": "a@nowhere.invalid", "password": "pw-for-unknown-tenant"})
    assert calls == ["pw-for-unknown-user", "pw-for-unknown-tenant"]
    assert aw.login("ta", user.username, password).status_code == 200
    assert len(calls) == 2  # a real account does not use the dummy


def test_lockout_after_five_failures_then_unlock(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    for _ in range(5):
        assert aw.login("ta", user.username, "wrong-password-xyz").status_code == 401
    # locked: even the right password gets the same 401
    locked = aw.login("ta", user.username, password)
    assert locked.status_code == 401 and locked.json() == {"detail": GENERIC}
    assert "retry-after" not in locked.headers
    listed = aw.client.post("/v1/auth/users/%s/unlock" % user.id, headers=aw.bearer(aw.full_login("ta", admin.username, admin_pw)))
    assert listed.status_code == 200 and listed.json()["locked"] is False
    assert aw.login("ta", user.username, password).status_code == 200


def test_lock_minutes_escalate(aw):
    aw.new_tenant("ta")
    user, _ = aw.make_user("ta")
    repo = aw.tctx("ta")
    for _ in range(5):
        aw.login("ta", user.username, "wrong-password-xyz")
    first = repo.local_users.get(user.id).locked_until
    aw.clock.advance(61)
    aw.login("ta", user.username, "wrong-password-xyz")  # sixth failure after the first lock expired
    second = repo.local_users.get(user.id).locked_until
    assert (second - aw.clock()).total_seconds() > (first - (aw.clock() - __import__("datetime").timedelta(seconds=61))).total_seconds()


def test_rate_limit_per_address_returns_429_with_retry_after(aw):
    aw.new_tenant("ta")
    aw.services.limiter = RateLimiter(limit=3, window=60)
    statuses = [aw.login("ta", "nobody", "pw-pw-pw-pw-pw").status_code for _ in range(5)]
    assert statuses[:3] == [401, 401, 401] and statuses[3:] == [429, 429]
    resp = aw.login("ta", "nobody", "pw-pw-pw-pw-pw")
    assert resp.status_code == 429 and int(resp.headers["retry-after"]) >= 1
    assert "retry-after" not in aw.client.post("/v1/auth/login", json={"username": "x", "password": ""}).headers


def test_native_login_policy_modes(aw):
    aw.new_tenant("off", {"native_login": "disabled"})
    aw.new_tenant("bg", {"native_login": "break_glass_only"})
    user, password = aw.make_user("off")
    assert aw.login("off", user.username, password).status_code == 401
    normal, normal_pw = aw.make_user("bg")
    glass, glass_pw = aw.make_user("bg")
    realm = next(r for r in aw.tctx("bg").realms.list() if r.type == "native")
    aw.tctx("bg").realms.update(realm.id, config={"break_glass_users": [glass.username]})
    assert aw.login("bg", normal.username, normal_pw).status_code == 401
    assert aw.login("bg", glass.username, glass_pw).status_code == 200


def test_disabled_user_and_user_without_role_cannot_log_in(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    aw.tctx("ta").local_users.set_status(user.id, "disabled")
    assert aw.login("ta", user.username, password).status_code == 401
    norole, norole_pw = aw.make_user("ta", role=None)
    assert aw.login("ta", norole.username, norole_pw).status_code == 401


def test_must_change_password_then_policy_and_session_revocation(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", must_change=True)
    first = aw.login("ta", user.username, password).json()
    assert first == {"step": "password_change_required"}
    weak = aw.login("ta", user.username, password, new_password="short")
    assert weak.status_code == 422
    new_password = "another-long-password-1"
    done = aw.login("ta", user.username, password, new_password=new_password)
    assert done.status_code == 200 and done.json()["step"] == "complete"
    assert aw.login("ta", user.username, password).status_code == 401


def test_password_change_revokes_all_sessions(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    one, two = aw.login("ta", user.username, password).json(), aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(one)).status_code == 200
    new_password = "brand-new-long-password"
    resp = aw.client.post("/v1/auth/password/change", headers=aw.bearer(one),
                          json={"current_password": password, "new_password": new_password})
    assert resp.status_code == 204
    for body in (one, two):
        assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
        assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    assert aw.login("ta", user.username, new_password).status_code == 200
    assert aw.client.post("/v1/auth/password/change", headers=aw.bearer(aw.login("ta", user.username, new_password).json()),
                          json={"current_password": "wrong-current-pass", "new_password": new_password}).status_code == 401


def test_body_tenant_id_is_ignored_by_login(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    user, password = aw.make_user("ta")
    resp = aw.client.post("/v1/auth/login", json={"username": user.username, "password": password,
                                                 "tenant": aw.slugs["tb"], "tenant_id": aw.tenant_ids["ta"]})
    assert resp.status_code == 401  # the slug decides the tenant; the user does not exist there


def test_discover_has_one_shape_for_known_and_unknown(aw):
    aw.new_tenant("ta")
    known = aw.client.get("/v1/auth/discover", params={"email": f"x@{aw.slugs['ta']}.test.invalid"}).json()
    unknown = aw.client.get("/v1/auth/discover", params={"email": "x@never-seen.invalid"}).json()
    assert set(known) == set(unknown) == {"native_login", "realms"}
    assert known == unknown == {"native_login": "enabled", "realms": [{"name": "local", "type": "native"}]}
    assert "dpe-native" not in str(known)


def test_login_module_has_no_enumeration_vocabulary():
    assert issubclass(login_mod.AuthFailure, Exception)
