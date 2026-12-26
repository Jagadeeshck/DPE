"""Pilot hardening of the authentication realms (task 22.11): MFA beyond login, policy changes that end live
sessions, MFA endpoints for native identities only, no lockout of accounts by strangers, a total SSRF fetch deadline,
atomic bootstrap and rate limiting behind a trusted proxy."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from auth_world import aw, mem  # noqa: F401
from idp import Idp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "properties"))
from dpe.tenancy import DEFAULT_TENANT_ID, TenantStatus  # noqa: E402
from dpe_api.auth_realms import passwords  # noqa: E402
from dpe_api.auth_realms.bootstrap import FIRST_ADMIN, PLATFORM_ADMIN, bootstrap, run_bootstrap  # noqa: E402
from dpe_api.auth_realms.services import AccountThrottle, RealmServices  # noqa: E402
from dpe_api.auth_realms.ssrf import SafeFetcher, SsrfError  # noqa: E402
from dpe_api.auth_realms.tokens import generate_rsa_pem  # noqa: E402
from dpe_store.models import SecretRef  # noqa: E402

MFA_REQUIRED = {"code": "mfa_required", "message": "Multi-factor authentication is required"}
UNAUTHORIZED = {"code": "unauthorized", "message": "Invalid or missing credential"}
NOT_FOUND = {"detail": {"code": "not_found", "message": "Resource not found"}}


def _promote(aw, tenant, user, role):
    repo = aw.tctx(tenant)
    mapping = next(m for m in repo.role_mappings.list() if m.name == f"local:{user.username}")
    repo.role_mappings.update(mapping.id, roles=[role])


# -- 1. MFA beyond login ------------------------------------------------------------------------------------------


def test_a_viewer_session_promoted_to_admin_needs_mfa_on_requests_and_refresh(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    user, password = aw.make_user("ta", role="viewer")
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    _promote(aw, "ta", user, "admin")
    for path in ("/v1/me", "/v1/auth/realms"):
        denied = aw.client.get(path, headers=aw.bearer(body))
        assert denied.status_code == 401 and denied.json() == {"detail": MFA_REQUIRED}
    refreshed = aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert refreshed.status_code == 401 and refreshed.json() == {"detail": MFA_REQUIRED}
    # the console sends the user to the MFA step; the session itself can do it (enrol, then verify)
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(body))
    assert enrol.status_code == 200
    wrong = aw.client.post("/v1/auth/mfa/verify", json={"code": "000000"}, headers=aw.bearer(body))
    assert wrong.status_code == 401
    done = aw.client.post("/v1/auth/mfa/verify", json={"code": aw.totp(enrol.json()["secret"])},
                          headers=aw.bearer(body))
    assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
    assert aw.client.get("/v1/auth/realms", headers=aw.bearer(body)).status_code == 200
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 200


def test_an_enrolled_user_steps_up_with_a_recovery_code(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    user, password = aw.make_user("ta", role="viewer")
    old = aw.login("ta", user.username, password).json()  # a session from before the user enrolled
    first = aw.login("ta", user.username, password).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(first)).json()
    done = aw.client.post("/v1/auth/mfa/verify", json={"code": aw.totp(enrol["secret"])}, headers=aw.bearer(first))
    codes = done.json()["recovery_codes"]
    assert aw.login("ta", user.username, password).json()["step"] == "mfa_required"  # enrolled: sign-in asks
    _promote(aw, "ta", user, "admin")
    denied = aw.client.get("/v1/me", headers=aw.bearer(old))
    assert denied.status_code == 401 and denied.json() == {"detail": MFA_REQUIRED}
    wrong = aw.client.post("/v1/auth/mfa/verify", json={"recovery_code": "wrong-recovery-code"},
                           headers=aw.bearer(old))
    assert wrong.status_code == 401
    stepped = aw.client.post("/v1/auth/mfa/verify", json={"recovery_code": codes[0]}, headers=aw.bearer(old))
    assert stepped.status_code == 200 and stepped.json() == {"step": "verified"}
    assert aw.client.get("/v1/me", headers=aw.bearer(old)).status_code == 200
    reused = aw.client.post("/v1/auth/mfa/verify", json={"recovery_code": codes[0]}, headers=aw.bearer(old))
    assert reused.status_code == 401


def test_a_tenant_can_mark_more_roles_as_mfa_required(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["builder"]}})
    builder, password = aw.make_user("ta", role="builder")
    viewer, viewer_pw = aw.make_user("ta", role="viewer")
    assert aw.login("ta", builder.username, password).json()["step"] == "mfa_enrol"
    assert aw.login("ta", viewer.username, viewer_pw).json()["step"] == "complete"
    body = aw.login("ta", viewer.username, viewer_pw).json()
    _promote(aw, "ta", viewer, "builder")
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).json() == {"detail": MFA_REQUIRED}


def test_a_role_change_through_the_api_revokes_the_users_sessions(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    user, password = aw.make_user("ta", role="viewer")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    assert aw.client.put(f"/v1/auth/users/{user.id}", json={"role": "builder"}, headers=h).status_code == 200
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    # a role mapping change that moves a user does the same
    again = aw.login("ta", user.username, password).json()
    mapping = next(m for m in aw.tctx("ta").role_mappings.list() if m.name == f"local:{user.username}")
    assert aw.client.put(f"/v1/auth/role-mappings/{mapping.id}", json={"roles": ["viewer"]},
                         headers=h).status_code == 200
    assert aw.client.get("/v1/me", headers=aw.bearer(again)).status_code == 401
    events = [e for e in aw.tctx("ta").audit.list() if e.action == "auth_session.user_revoked"]
    assert any(e.metadata.get("reason") == "role_changed" for e in events)


# -- 2. policy changes end live sessions ---------------------------------------------------------------------------


def test_a_live_session_is_cached_for_at_most_thirty_seconds(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="viewer")
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    session = aw.tctx("ta").auth_sessions.get_by_hash(
        __import__("dpe_api.authn", fromlist=["hash_token"]).hash_token(body["refresh_token"]))
    aw.tctx("ta").auth_sessions.revoke_family(session.id, "test")  # another process revoked it: no cache clear here
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200  # still inside the cache window
    aw.clock.advance(31)
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401


def test_disabling_the_native_realm_ends_sessions_at_once_and_audits(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    user, password = aw.make_user("ta", role="viewer")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    native = next(r for r in aw.tctx("ta").realms.list() if r.type == "native")
    assert aw.client.put(f"/v1/auth/realms/{native.id}", json={"enabled": False}, headers=h).status_code == 200
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    assert any(e.action == "auth_session.user_revoked" and e.metadata.get("reason") == "realm_changed"
               for e in aw.tctx("ta").audit.list())


def test_deleting_the_native_realm_ends_sessions(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    user, password = aw.make_user("ta", role="viewer")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    body = aw.login("ta", user.username, password).json()
    native = next(r for r in aw.tctx("ta").realms.list() if r.type == "native")
    assert aw.client.delete(f"/v1/auth/realms/{native.id}", headers=h).status_code == 204
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401


@pytest.mark.parametrize("action", ["disable", "lock", "delete"])
def test_disabling_or_locking_a_user_ends_the_sessions_at_once(aw, action):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    user, password = aw.make_user("ta", role="viewer")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    body = aw.login("ta", user.username, password).json()
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 200
    if action == "disable":
        resp = aw.client.put(f"/v1/auth/users/{user.id}", json={"status": "disabled"}, headers=h)
    elif action == "lock":
        resp = aw.client.post(f"/v1/auth/users/{user.id}/lock", headers=h)
    else:
        resp = aw.client.delete(f"/v1/auth/users/{user.id}", headers=h)
    assert resp.status_code in (200, 204)
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).status_code == 401
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401


def test_a_lock_set_directly_ends_the_session_when_the_cache_expires_and_blocks_refresh(mem):
    mem.new_tenant("ta")
    user, password = mem.make_user("ta", role="viewer")
    body = mem.login("ta", user.username, password).json()
    mem.tctx("ta").local_users.lock(user.id, mem.clock() + __import__("datetime").timedelta(days=1))
    assert mem.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    assert mem.client.get("/v1/me", headers=mem.bearer(body)).status_code == 401


def test_native_login_disabled_ends_sessions_and_break_glass_only_keeps_break_glass(mem):
    mem.new_tenant("ta")
    tenant = mem.repo.platform.tenants.get(mem.tenant_ids["ta"])
    native = next(r for r in mem.tctx("ta").realms.list() if r.type == "native")
    mem.tctx("ta").realms.update(native.id, config={"break_glass_users": ["glass"]})
    glass, glass_pw = mem.make_user("ta", username="glass", role="viewer")
    other, other_pw = mem.make_user("ta", role="viewer")
    sessions = {u.username: mem.login("ta", u.username, pw).json() for u, pw in ((glass, glass_pw), (other, other_pw))}
    for body in sessions.values():
        assert mem.client.get("/v1/me", headers=mem.bearer(body)).status_code == 200
    tenant.settings["native_login"] = "break_glass_only"
    mem.services.sessions.clear()  # what the process that changed the setting does; others wait for the cache
    assert mem.client.get("/v1/me", headers=mem.bearer(sessions["glass"])).status_code == 200
    assert mem.client.get("/v1/me", headers=mem.bearer(sessions[other.username])).status_code == 401
    refreshed = mem.client.post("/v1/auth/refresh", json={"refresh_token": sessions["glass"]["refresh_token"]})
    assert refreshed.status_code == 200
    tenant.settings["native_login"] = "disabled"
    mem.services.sessions.clear()
    assert mem.client.get("/v1/me", headers=mem.bearer(sessions["glass"])).status_code == 401
    assert mem.client.post("/v1/auth/refresh",
                           json={"refresh_token": refreshed.json()["refresh_token"]}).status_code == 401


def test_rotating_away_a_signing_key_revokes_its_sessions(mem):
    mem.new_tenant("ta")
    user, password = mem.make_user("ta", role="viewer")
    body = mem.login("ta", user.username, password).json()
    old_kid = next(k.kid for k in mem.repo.platform.signing_keys.list())
    family = mem.tctx("ta").auth_sessions.get_by_hash(
        __import__("dpe_api.authn", fromlist=["hash_token"]).hash_token(body["refresh_token"]))
    assert family.signing_kid == old_kid
    new_ref = SecretRef(backend="env", name="DPE_TEST_SIGNING_KEY_2", scope="platform")
    mem.backend.values[new_ref.name] = generate_rsa_pem()
    mem.services.signer.rotate(new_ref)
    assert mem.services.signer.retire(old_kid)
    mem.services.sessions.clear()
    assert mem.client.get("/v1/me", headers=mem.bearer(body)).status_code == 401
    assert mem.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    assert mem.tctx("ta").auth_sessions.get(family.id).status == "revoked"
    assert mem.tctx("ta").auth_sessions.get(family.id).revoked_reason == "signing_key_retired"


def test_a_refresh_moves_the_session_to_the_new_signing_key(mem):
    mem.new_tenant("ta")
    user, password = mem.make_user("ta", role="viewer")
    body = mem.login("ta", user.username, password).json()
    new_ref = SecretRef(backend="env", name="DPE_TEST_SIGNING_KEY_3", scope="platform")
    mem.backend.values[new_ref.name] = generate_rsa_pem()
    new_kid = mem.services.signer.rotate(new_ref)
    again = mem.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).json()
    family = mem.tctx("ta").auth_sessions.get_by_hash(
        __import__("dpe_api.authn", fromlist=["hash_token"]).hash_token(again["refresh_token"]))
    assert family.signing_kid == new_kid


# -- 3. MFA endpoints are for native identities only -----------------------------------------------------------------


def test_external_identities_get_404_on_the_mfa_endpoints_even_with_a_local_sub(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    local, _ = aw.make_user("ta", role="viewer")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    idp = Idp()
    idp.publish(aw.fetcher)
    assert aw.client.post("/v1/auth/realms", json={"type": "oidc", "name": "corp", "config": {
        "issuer": idp.issuer, "audience": "aud-corp"}}, headers=h).status_code == 201
    assert aw.client.post("/v1/auth/role-mappings", headers=h, json={
        "name": "corp-all", "roles": ["viewer"],
        "rules": {"field": {"name": "realm", "equals": "corp"}}}).status_code == 201
    external = {"Authorization": "Bearer " + idp.token("aud-corp", subject=local.id)}
    assert aw.client.get("/v1/me", headers=external).status_code == 200  # a valid external identity ...
    for path, payload in (("/v1/auth/mfa/enroll", {}), ("/v1/auth/mfa/verify", {"code": "123456"})):
        assert aw.client.post(path, json=payload, headers=external).status_code == 404  # ... but not a native one
    assert aw.tctx("ta").local_users.get(local.id).mfa.totp_ref is None  # nothing was started on the local account


# -- 4. lockout cannot be used against admins ---------------------------------------------------------------------


def test_strangers_cannot_lock_out_the_admin_but_a_burst_is_audited(mem, caplog):
    mem.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = mem.make_user("ta", username="admin", role="admin")
    mem.services.limiter.limit = 10_000
    with caplog.at_level(logging.WARNING, logger="dpe.auth"):
        for _ in range(12):
            mem.login("ta", "admin", "wrong-password-xyz")
            mem.clock.advance(40)  # a slow guesser that keeps inside the delays
    assert mem.tctx("ta").local_users.get(admin.id).locked_until is None
    assert any(e.action == "auth.login_burst" for e in mem.tctx("ta").audit.list())
    assert "failed sign-ins" in caplog.text and "wrong-password-xyz" not in caplog.text
    # the real owner is delayed by at most the short account delay, never locked out
    mem.clock.advance(60)
    owner = mem.login("ta", "admin", password)
    assert owner.status_code == 200 and owner.json()["step"] in ("mfa_enrol", "mfa_required")


def test_progressive_delays_per_source_and_per_account():
    now = [0.0]
    throttle = AccountThrottle(clock=lambda: now[0])
    for _ in range(AccountThrottle.SOURCE_FREE):
        assert throttle.retry_after("acct", "10.0.0.1") is None
        throttle.record_failure("acct", "10.0.0.1")
    assert throttle.retry_after("acct", "10.0.0.1") == 2  # this address now waits
    assert throttle.retry_after("acct", "10.0.0.2") is None  # another address is not held back by it
    assert throttle.retry_after("other", "10.0.0.1") is None  # nor is another account
    now[0] += 5
    assert throttle.retry_after("acct", "10.0.0.1") is None
    for source in range(AccountThrottle.ACCOUNT_FREE):  # guessing spread over many addresses: the account slows down
        throttle.record_failure("acct", f"198.51.100.{source}")
    wait = throttle.retry_after("acct", "203.0.113.9")
    assert wait is not None and wait <= AccountThrottle.MAX_ACCOUNT_DELAY + 1  # short: never a lock
    now[0] += AccountThrottle.QUIET_SECONDS + 1
    assert throttle.retry_after("acct", "203.0.113.9") is None
    throttle.record_failure("acct", "x")
    throttle.record_success("acct", "x")
    assert throttle.retry_after("acct", "x") is None


def test_a_throttled_attempt_answers_429_the_same_for_known_and_unknown_accounts(mem):
    mem.new_tenant("ta")
    user, _ = mem.make_user("ta", role="viewer")
    mem.services.limiter.limit = 10_000
    mem.services.throttle = AccountThrottle(clock=lambda: 0.0)  # frozen: a slow host cannot let the delay expire
    for name in (user.username, "no-such-user"):
        for _ in range(AccountThrottle.SOURCE_FREE):
            assert mem.login("ta", name, "wrong-password-xyz").status_code == 401
    known = mem.login("ta", user.username, "wrong-password-xyz")
    unknown = mem.login("ta", "no-such-user", "wrong-password-xyz")
    assert known.status_code == unknown.status_code == 429
    assert known.json() == unknown.json()


def test_lock_route_isolation(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    admin_a, pw_a = aw.make_user("ta", role="admin")
    admin_b, pw_b = aw.make_user("tb", role="admin")
    victim_b, _ = aw.make_user("tb", role="viewer")
    ha = aw.bearer(aw.full_login("ta", admin_a.username, pw_a))
    # another tenant's user looks like a missing one (404), and nothing was locked
    other = aw.client.post(f"/v1/auth/users/{victim_b.id}/lock", headers=ha)
    missing = aw.client.post("/v1/auth/users/00000000-0000-0000-0000-000000000000/lock", headers=ha)
    assert other.status_code == missing.status_code == 404 and other.json() == missing.json() == NOT_FOUND
    assert aw.tctx("tb").local_users.get(victim_b.id).locked_until is None
    # a viewer cannot lock
    viewer_a, pw_v = aw.make_user("ta", role="viewer")
    hv = aw.bearer(aw.login("ta", viewer_a.username, pw_v).json())
    assert aw.client.post(f"/v1/auth/users/{viewer_a.id}/lock", headers=hv).status_code == 403
    # a suspended tenant cannot write
    own, _ = aw.make_user("ta", role="viewer")
    aw.repo.platform.tenants.set_status(aw.tenant_ids["ta"], TenantStatus.suspended)
    assert aw.client.post(f"/v1/auth/users/{own.id}/lock", headers=ha).status_code == 403


def test_mfa_step_up_routes_keep_tenants_apart(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    user_a, pw_a = aw.make_user("ta", role="viewer")
    body = aw.login("ta", user_a.username, pw_a).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(body))
    assert enrol.status_code == 200
    # the secret is stored under tenant a's scope only
    assert enrol.json()["secret"] not in str(aw.tctx("tb").local_users.list())
    # a body tenant_id is ignored; the tenant comes from the credential
    other = aw.client.post("/v1/auth/mfa/verify", json={"code": "000000", "tenant_id": aw.tenant_ids["tb"]},
                           headers=aw.bearer(body))
    assert other.status_code == 401


# -- 5. SSRF fetch deadline and negative cache ------------------------------------------------------------------------

PUBLIC = "93.184.216.34"


def test_a_slow_fetch_hits_the_total_deadline_and_is_negatively_cached():
    clock = [0.0]
    calls = []

    def slow(host, ip, port, path, timeout, max_bytes, deadline):
        calls.append(path)
        clock[0] += 11.0  # drips bytes: every socket read is inside the per-socket timeout, the total is not
        return 200, b"{}"

    fetcher = SafeFetcher(resolver=lambda h, p: [PUBLIC], transport=slow, deadline=10.0, clock=lambda: clock[0])
    with pytest.raises(SsrfError, match="timed out"):
        fetcher.get_json("https://idp.example.test/keys")
    with pytest.raises(SsrfError):  # the failure is remembered: no second outbound call
        fetcher.get_json("https://idp.example.test/keys")
    assert len(calls) == 1
    clock[0] += 16.0  # after the negative-cache time a new attempt is made
    with pytest.raises(SsrfError):
        fetcher.get_json("https://idp.example.test/keys")
    assert len(calls) == 2


def test_the_real_transport_stops_at_the_deadline():
    import time

    from dpe_api.auth_realms import ssrf

    started = time.monotonic()
    with pytest.raises(ssrf.SsrfError):
        ssrf._transport("127.0.0.1", "127.0.0.1", 9, "/", 5.0, 1000, started - 1)  # the deadline has already passed
    assert time.monotonic() - started < 1.0


def test_a_fast_fetch_still_works_and_the_deadline_is_configurable():
    fetcher = SafeFetcher(resolver=lambda h, p: [PUBLIC], transport=lambda *a: (200, b'{"ok": true}'))
    assert fetcher.get_json("https://idp.example.test/x") == {"ok": True}
    import inspect

    from dpe_api.auth_realms.services import build_realm_services

    assert "DPE_AUTH_FETCH_DEADLINE_SECONDS" in inspect.getsource(build_realm_services)


def test_concurrent_fetches_are_capped():
    import threading

    gate = threading.Event()
    release = threading.Event()

    def blocked(*args):
        gate.set()
        release.wait(5)
        return 200, b"{}"

    fetcher = SafeFetcher(resolver=lambda h, p: [PUBLIC], transport=blocked, max_concurrent=1)
    worker = threading.Thread(target=lambda: fetcher.get_json("https://idp.example.test/a"))
    worker.start()
    gate.wait(5)
    with pytest.raises(SsrfError, match="too many"):
        fetcher.get_json("https://idp.example.test/b")
    release.set()
    worker.join(5)


# -- 6. bootstrap is atomic ------------------------------------------------------------------------------------------


def test_a_failed_delivery_leaves_pending_accounts_that_the_next_run_delivers(mem, tmp_path, monkeypatch, caplog):
    from dpe_api.auth_realms import bootstrap as bootstrap_mod

    env = {"DPE_BOOTSTRAP_DIR": str(tmp_path / "boot")}
    real = bootstrap_mod.write_one_time_password_file
    state = {"calls": 0}

    def flaky(directory, username, password):
        state["calls"] += 1
        if username == PLATFORM_ADMIN and state["calls"] == 2:
            raise OSError("disk full secret-leak-check")
        return real(directory, username, password)

    monkeypatch.setattr(bootstrap_mod, "write_one_time_password_file", flaky)
    with caplog.at_level(logging.DEBUG):
        assert run_bootstrap(mem.services, env) == []
    assert "secret-leak-check" not in caplog.text
    default = mem.repo.for_tenant(__import__("dpe_api.auth_realms.realms", fromlist=["system_ctx"]).system_ctx(
        mem.repo.platform.tenants.get(DEFAULT_TENANT_ID), "test"))
    users = {u.username: u for u in default.local_users.list()}
    assert {u.status for u in users.values()} == {"pending_delivery"}
    assert not list((tmp_path / "boot").glob("*.password"))  # the file of the first account was removed again
    # pending accounts cannot sign in, even with a password that was never delivered
    assert mem.client.post("/v1/auth/login", json={"username": FIRST_ADMIN, "password": "x" * 20}).status_code == 401
    paths = run_bootstrap(mem.services, env)  # the rerun gives new passwords and delivers them
    assert len(paths) == 2
    assert {u.status for u in default.local_users.list()} == {"active"}
    delivered = {Path(p).name.rsplit("-", 2)[0]: Path(p).read_text().strip() for p in paths}
    assert set(delivered) == {FIRST_ADMIN, PLATFORM_ADMIN}
    for name, password in delivered.items():
        user = default.local_users.get_by_username(name)
        assert passwords.verify_password(user.password_hash, password) and user.must_change_password
    assert run_bootstrap(mem.services, env) == [] and bootstrap(mem.services) == {}


def test_a_failed_secret_write_also_keeps_the_accounts_pending(mem):
    class Broken:
        def write(self, ref, value):
            raise RuntimeError("backend down")

    mem.services.secrets.write = Broken().write
    env = {"DPE_BOOTSTRAP_ADMIN_SECRET_REF": "env:DPE_ADMIN", "DPE_BOOTSTRAP_PLATFORM_SECRET_REF": "env:DPE_PLATFORM"}
    assert run_bootstrap(mem.services, env) == []
    from dpe_api.auth_realms.realms import system_ctx
    default = mem.repo.for_tenant(system_ctx(mem.repo.platform.tenants.get(DEFAULT_TENANT_ID), "test"))
    assert {u.status for u in default.local_users.list()} == {"pending_delivery"}
    assert bootstrap(mem.services).keys() == {FIRST_ADMIN, PLATFORM_ADMIN}  # a rerun starts over with new passwords


# -- 7. rate limiting behind the ingress -------------------------------------------------------------------------------


def test_forwarded_for_is_believed_only_from_a_trusted_proxy(mem):
    from dpe_api.auth_realms.services import parse_trusted_proxies

    services: RealmServices = mem.services
    services.trusted_proxies = parse_trusted_proxies("10.0.0.0/8")
    assert services.client_address("10.1.2.3", "198.51.100.7, 10.1.2.3") == "198.51.100.7"
    assert services.client_address("203.0.113.5", "198.51.100.7") == "203.0.113.5"  # not a proxy: header ignored
    services.trusted_proxies = ()
    assert services.client_address("10.1.2.3", "198.51.100.7") == "10.1.2.3"  # default: the socket peer


def test_account_delay_does_not_depend_on_the_client_address():
    throttle = AccountThrottle(clock=lambda: 0.0)
    for index in range(AccountThrottle.ACCOUNT_FREE):
        throttle.record_failure("acct", f"198.51.100.{index}")  # a different address every time
    assert throttle.retry_after("acct", "203.0.113.200") is not None


# -- property: a revoked or MFA-required session is never accepted ----------------------------------------------------

ROUTES = ["/v1/me", "/v1/auth/realms", "/v1/auth/users", "/v1/auth/role-mappings"]
ACTIONS = ["none", "revoke_family", "revoke_user", "disable_user", "lock_user", "promote_to_admin", "disable_realm",
           "step_up"]


@pytest.fixture(scope="module")
def _prop_world():
    from auth_world import AuthWorld
    from dpe_store import InMemoryRepository

    world = AuthWorld(InMemoryRepository())
    world.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    return world


# Feature: dpe-multitenant-platform, Property (task 22.11, not yet numbered in design.md): a revoked or
# MFA-required session is never accepted on any authenticated route
@settings(max_examples=100, deadline=None, suppress_health_check=list(HealthCheck))
@given(start=st.sampled_from(["viewer", "builder"]), actions=st.lists(st.sampled_from(ACTIONS), max_size=3),
       route=st.sampled_from(ROUTES))
def test_property_a_revoked_or_mfa_required_session_is_never_accepted(_prop_world, start, actions, route):
    import datetime

    from dpe_api.authn import hash_token

    w = _prop_world
    user, password = w.make_user("ta", role=start)
    body = w.login("ta", user.username, password).json()
    repo = w.tctx("ta")
    family = repo.auth_sessions.get_by_hash(hash_token(body["refresh_token"]))
    role, revoked, mfa_ok = start, False, False
    for action in actions:
        if action == "revoke_family":
            repo.auth_sessions.revoke_family(family.id, "test")
            revoked = True
        elif action == "revoke_user":
            repo.auth_sessions.revoke_user(user.id, "test")
            revoked = True
        elif action == "disable_user":
            repo.local_users.set_status(user.id, "disabled")
            revoked = True
        elif action == "lock_user":
            repo.local_users.lock(user.id, w.clock() + datetime.timedelta(days=1))
            revoked = True
        elif action == "promote_to_admin":
            _promote(w, "ta", user, "admin")
            role = "admin"
        elif action == "disable_realm":
            native = next(r for r in repo.realms.list() if r.type == "native")
            repo.realms.update(native.id, enabled=False)
            revoked = True
        elif action == "step_up" and not revoked:
            enrol = w.client.post("/v1/auth/mfa/enroll", json={}, headers=w.bearer(body))
            if enrol.status_code == 200:
                done = w.client.post("/v1/auth/mfa/verify", json={"code": w.totp(enrol.json()["secret"])},
                                     headers=w.bearer(body))
                mfa_ok = done.status_code == 200
        w.services.sessions.clear()  # the 30 second cache is covered by its own test
    try:
        response = w.client.get(route, headers=w.bearer(body))
        if revoked:
            assert response.status_code == 401
        elif role == "admin" and not mfa_ok:
            assert response.status_code == 401 and response.json()["detail"] == MFA_REQUIRED
        # an accepted request never goes to a session that is revoked or lacks a needed second factor
        if response.status_code < 400:
            assert not revoked and (role != "admin" or mfa_ok)
    finally:
        # restore the shared tenant for the next example
        native = next((r for r in repo.realms.list() if r.type == "native"), None)
        if native is not None and not native.enabled:
            repo.realms.update(native.id, enabled=True)
