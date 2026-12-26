from __future__ import annotations

import json
import logging

from auth_world import aw, mem  # noqa: F401


def _events(aw, tenant):
    return [e.model_dump(mode="json") for e in aw.tctx(tenant).audit.list()]


def test_a_full_login_mfa_refresh_reset_flow_leaks_no_secret(mem, caplog):  # noqa: F811
    aw = mem
    caplog.set_level(logging.DEBUG)
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, admin_pw = aw.make_user("ta", role="admin")
    victim, victim_pw = aw.make_user("ta", role="viewer")
    secrets_seen = {"admin password": admin_pw, "victim password": victim_pw}

    step = aw.login("ta", admin.username, admin_pw).json()
    secrets_seen["mfa token"] = step["mfa_token"]
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    secrets_seen["totp secret"] = enrol["secret"]
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": aw.totp(enrol["secret"])}).json()
    secrets_seen["access token"], secrets_seen["refresh token"] = done["access_token"], done["refresh_token"]
    for index, code in enumerate(done["recovery_codes"]):
        secrets_seen[f"recovery {index}"] = code
    refreshed = aw.client.post("/v1/auth/refresh", json={"refresh_token": done["refresh_token"]}).json()
    secrets_seen["refreshed access"], secrets_seen["refreshed refresh"] = refreshed["access_token"], refreshed["refresh_token"]
    for _ in range(3):
        aw.login("ta", victim.username, "an-incorrect-password-1")
    reset = aw.client.put(f"/v1/auth/users/{victim.id}", json={"reset_password": True}, headers=aw.bearer(refreshed))
    assert reset.status_code == 200
    secrets_seen["admin one-time password"] = reset.json()["one_time_password"]  # returned once, never stored
    from dpe_api.auth_cli import reset_password

    _, cli_password = reset_password(aw.repo, victim.username, aw.slugs["ta"])
    secrets_seen["cli one-time password"] = cli_password
    weak = aw.client.post("/v1/auth/password/change", headers=aw.bearer(refreshed),
                          json={"current_password": admin_pw, "new_password": "x-weak"})
    assert weak.status_code == 422 and "x-weak" not in weak.text and admin_pw not in weak.text

    aw.client.post("/v1/auth/refresh", json={"refresh_token": done["refresh_token"]})  # reuse
    audit_text = json.dumps(_events(aw, "ta"))
    log_text = caplog.text
    for label, value in secrets_seen.items():
        if len(value) < 8:
            continue
        assert value not in audit_text, f"{label} found in an audit event"
        assert value not in log_text, f"{label} found in the log"
    actions = {e["action"] for e in _events(aw, "ta")}
    assert {"auth.login_succeeded", "auth.login_failed", "local_user.login_failed", "local_user.mfa_changed",
            "auth_session.created", "auth_session.reuse_detected", "auth.password_reset"} <= actions
    realm_events = [e for e in _events(aw, "ta") if e["action"] == "auth.login_succeeded"]
    assert all(e["metadata"].get("realm") for e in realm_events)
    assert all(e["actor_id"] for e in _events(aw, "ta"))


def test_error_text_goes_through_the_scrubber(aw):
    aw.new_tenant("ta")
    user, _ = aw.make_user("ta", role="admin")
    token_like = "Bearer abcdefghijklmnop12345678"
    resp = aw.client.post("/v1/auth/login", json={"username": user.username, "password": "x", "new_password": token_like})
    assert token_like not in resp.text
    bad = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={
        "type": "oidc", "name": "x", "config": {"issuer": "https://i.test.invalid", "audience": "a",
                                               "client_secret": "password=hunter2hunter2"}})
    assert bad.status_code == 422 and "hunter2" not in bad.text
