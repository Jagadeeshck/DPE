from __future__ import annotations

from auth_world import aw  # noqa: F401
from dpe_api.auth_realms.tokens import split_refresh_token


def _refresh(aw, token):
    return aw.client.post("/v1/auth/refresh", json={"refresh_token": token})


def test_refresh_rotates_and_the_new_pair_works(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="builder")
    first = aw.login("ta", user.username, password).json()
    second = _refresh(aw, first["refresh_token"])
    assert second.status_code == 200
    body = second.json()
    assert body["refresh_token"] != first["refresh_token"] and body["access_token"] != first["access_token"]
    assert split_refresh_token(body["refresh_token"]) == (False, aw.tenant_ids["ta"])
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).json()["role"] == "builder"
    assert _refresh(aw, body["refresh_token"]).status_code == 200


def test_reusing_a_rotated_refresh_token_revokes_the_family(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    first = aw.login("ta", user.username, password).json()
    second = _refresh(aw, first["refresh_token"]).json()
    reuse = _refresh(aw, first["refresh_token"])
    assert reuse.status_code == 401
    assert _refresh(aw, second["refresh_token"]).status_code == 401  # the whole family is gone
    assert aw.client.get("/v1/me", headers=aw.bearer(second)).status_code == 401  # and its access tokens
    actions = [e.action for e in aw.tctx("ta").audit.list()]
    assert "auth_session.reuse_detected" in actions


def test_expired_unknown_and_malformed_refresh_tokens_are_401(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    aw.services.refresh_ttl = -5
    expired = aw.login("ta", user.username, password).json()
    assert _refresh(aw, expired["refresh_token"]).status_code == 401
    aw.services.refresh_ttl = 3600
    good = aw.login("ta", user.username, password).json()
    tenant_id = aw.tenant_ids["ta"]
    for token in ("garbage", f"rt1.{tenant_id}.not-a-real-token", f"rt1.{'0' * 8}.x", "rt1..", "x" * 300):
        assert _refresh(aw, token).status_code == 401
    assert _refresh(aw, good["refresh_token"].replace("rt1.", "rtp.", 1)).status_code == 401  # prefix is hashed too
    assert _refresh(aw, good["refresh_token"]).status_code == 200


def test_logout_revokes_the_session_and_access_tokens(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    assert aw.client.post("/v1/auth/logout", json={"refresh_token": body["refresh_token"]}).status_code == 204
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
    assert _refresh(aw, body["refresh_token"]).status_code == 401
    assert aw.client.post("/v1/auth/logout", json={"refresh_token": "nonsense"}).status_code == 204


def test_refresh_stops_when_the_user_is_disabled_or_loses_the_role(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="viewer")
    body = aw.login("ta", user.username, password).json()
    mapping = next(m for m in aw.tctx("ta").role_mappings.list() if m.name == f"local:{user.username}")
    aw.tctx("ta").role_mappings.delete(mapping.id)
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
    assert _refresh(aw, body["refresh_token"]).status_code == 401
    other, other_pw = aw.make_user("ta")
    live = aw.login("ta", other.username, other_pw).json()
    aw.tctx("ta").local_users.set_status(other.id, "disabled")
    assert aw.client.get("/v1/me", headers=aw.bearer(live)).status_code == 401
    assert _refresh(aw, live["refresh_token"]).status_code == 401
