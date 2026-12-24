"""Platform operator accounts, per-route cross-tenant 404s, concurrency, one-time password expiry, proxies, key caches."""

from __future__ import annotations

import threading
from datetime import timedelta
from uuid import uuid4

import pytest

from auth_world import aw, mem  # noqa: F401
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe_api.auth_realms import mfa as mfa_mod
from dpe_api.auth_realms import passwords
from dpe_api.auth_realms.jwks import KeyCache
from dpe_api.auth_realms.mfa import ReplayGuard
from dpe_api.auth_realms.realms import system_ctx
from dpe_api.auth_realms.services import parse_trusted_proxies
from dpe_api.auth_realms.ssrf import SsrfError
from dpe_api.auth_realms.tokens import SigningKeyManager, generate_rsa_pem
from dpe_store.models import SecretRef

NOT_FOUND = {"detail": {"code": "not_found", "message": "Resource not found"}}


# -- platform operator accounts ------------------------------------------------------------------------------------

def _operator_login(aw):
    username, password = aw.ensure_platform_admin()
    step = aw.client.post("/v1/auth/platform/login", json={"username": username, "password": password}).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"],
                                                       "code": aw.totp(enrol["secret"])}).json()
    return username, aw.bearer(done)


def _default_admin(aw):
    """A static admin token of the default tenant (the harness creates tokens for tenants a and b only)."""
    from dpe.tenancy import Role
    from dpe_api.authn import hash_token

    aw.tokens.add_hashed_token(hash_token("default-admin"), DEFAULT_TENANT_ID, "default-admin", Role.admin)
    return aw.headers("default")


def _default_repo(aw):
    return aw.repo.for_tenant(system_ctx(aw.repo.platform.tenants.get(DEFAULT_TENANT_ID), "test-setup"))


def test_default_tenant_admin_cannot_see_or_manage_operator_accounts(aw):
    username, platform_headers = _operator_login(aw)
    operator = _default_repo(aw).local_users.get_by_username(username)
    h = _default_admin(aw)
    c = aw.client
    assert operator.id not in [u["id"] for u in c.get("/v1/auth/users", headers=h).json()["items"]]
    missing = str(uuid4())
    for method, path, body in [
        ("put", f"/v1/auth/users/{operator.id}", {"reset_password": True}),
        ("put", f"/v1/auth/users/{operator.id}", {"status": "disabled"}),
        ("put", f"/v1/auth/users/{operator.id}", {"role": "admin"}),
        ("post", f"/v1/auth/users/{operator.id}/unlock", None),
        ("delete", f"/v1/auth/users/{operator.id}", None),
    ]:
        resp = c.request(method, path, json=body, headers=h)
        assert resp.status_code == 404 and resp.json() == NOT_FOUND, (method, path, resp.text)
        gone = c.request(method, path.replace(operator.id, missing), json=body, headers=h)
        assert gone.status_code == 404 and gone.json() == resp.json()
    fresh = _default_repo(aw).local_users.get(operator.id)
    assert fresh.status == "active" and fresh.password_hash == operator.password_hash
    # an operator name that is not created yet is reserved too
    aw.repo.platform.realms.create_platform("native", f"ops-{uuid4().hex[:6]}", {"operators": ["future-op"]})
    assert c.post("/v1/auth/users", headers=h, json={"username": "future-op"}).status_code == 409
    assert c.post("/v1/auth/users", headers=h, json={"username": "FUTURE-OP"}).status_code == 409
    assert _default_repo(aw).local_users.get_by_username("future-op") is None
    # the operator still signs in on the platform chain
    assert c.get("/v1/auth/platform/users", headers=platform_headers).status_code == 200


def test_operator_names_are_reserved_only_in_the_default_tenant(aw):
    aw.ensure_platform_admin()
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="admin")
    h = aw.bearer(aw.full_login("ta", user.username, password))
    assert aw.client.post("/v1/auth/users", headers=h, json={"username": "platform-admin"}).status_code == 201


def test_platform_operators_manage_operator_accounts_through_the_platform_chain(aw):
    username, platform_headers = _operator_login(aw)
    c = aw.client
    listed = c.get("/v1/auth/platform/users", headers=platform_headers).json()["items"]
    operator = next(u for u in listed if u["username"] == username)
    assert set(operator) >= {"id", "status", "mfa_enrolled", "locked"} and "password_hash" not in operator
    reset = c.put(f"/v1/auth/platform/users/{operator['id']}", headers=platform_headers, json={"reset_password": True})
    assert reset.status_code == 200 and reset.json()["must_change_password"] and reset.json()["one_time_password"]
    stored = _default_repo(aw).local_users.get(operator["id"])
    assert stored.password_expires_at is not None
    assert c.get("/v1/auth/platform/users", headers=platform_headers).status_code == 401  # sessions revoked by reset
    # non-operator default-tenant users are not reachable through the platform routes
    aw.services.replay = ReplayGuard()  # the same TOTP time step again: start a fresh replay memory
    _, platform_headers = _operator_login(aw)
    plain = _default_repo(aw).local_users.create(f"plain-{uuid4().hex[:6]}", "", passwords.hash_password(
        "a-long-enough-password-1"), False)
    for method, path in (("put", f"/v1/auth/platform/users/{plain.id}"),
                         ("post", f"/v1/auth/platform/users/{plain.id}/unlock")):
        resp = c.request(method, path, headers=platform_headers, json={"status": "disabled"})
        assert resp.status_code == 404
    assert c.post(f"/v1/auth/platform/users/{operator['id']}/unlock", headers=platform_headers).status_code == 200
    # tenant credentials never reach the platform user routes
    for headers in (_default_admin(aw), aw.headers("a"), {}):
        assert c.get("/v1/auth/platform/users", headers=headers).status_code == 401
        assert c.put(f"/v1/auth/platform/users/{operator['id']}", headers=headers,
                     json={"status": "disabled"}).status_code == 401


# -- cross-tenant 404, one route at a time -------------------------------------------------------------------------

def _foreign_records(aw):
    trepo = aw.repo.for_tenant(system_ctx(aw.repo.platform.tenants.get(aw.tenant_ids["a"]), "test-setup"))
    realm = trepo.realms.create("native", f"n-{uuid4().hex[:6]}", {})
    mapping = trepo.role_mappings.create(f"m-{uuid4().hex[:6]}", ["viewer"], {})
    user = trepo.local_users.create(f"u-{uuid4().hex[:6]}", "", "x" * 20, False)
    return {"realm": realm.id, "mapping": mapping.id, "user": user.id}


ID_ROUTES = [
    ("put", "/v1/auth/realms/{realm}", {"name": "x"}),
    ("delete", "/v1/auth/realms/{realm}", None),
    ("post", "/v1/auth/realms/{realm}/test", {}),
    ("put", "/v1/auth/role-mappings/{mapping}", {"name": "x"}),
    ("delete", "/v1/auth/role-mappings/{mapping}", None),
    ("put", "/v1/auth/users/{user}", {"status": "disabled"}),
    ("put", "/v1/auth/users/{user}", {"reset_password": True}),
    ("delete", "/v1/auth/users/{user}", None),
    ("post", "/v1/auth/users/{user}/unlock", None),
]


@pytest.mark.parametrize("method,template,body", ID_ROUTES)
def test_cross_tenant_id_is_404_like_a_missing_id(aw, method, template, body):
    ids = _foreign_records(aw)
    b = aw.headers("b")
    foreign = aw.client.request(method, template.format(**ids), json=body, headers=b)
    missing = aw.client.request(method, template.format(**{k: str(uuid4()) for k in ids}), json=body, headers=b)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == NOT_FOUND


def test_refresh_and_logout_with_another_tenants_prefix_do_not_reach_the_session(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    user, password = aw.make_user("ta")
    body = aw.login("ta", user.username, password).json()
    random_part = body["refresh_token"].split(".", 2)[2]
    forged = f"rt1.{aw.tenant_ids['tb']}.{random_part}"
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": forged}).status_code == 401
    assert aw.client.post("/v1/auth/logout", json={"refresh_token": forged}).status_code == 204
    assert aw.client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 200


# -- concurrency ---------------------------------------------------------------------------------------------------

def _race(n, call):
    barrier = threading.Barrier(n)
    results = []

    def run():
        barrier.wait()
        results.append(call())

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_refresh_of_one_token_succeeds_at_most_once(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    token = aw.login("ta", user.username, password).json()["refresh_token"]
    codes = _race(4, lambda: aw.client.post("/v1/auth/refresh", json={"refresh_token": token}).status_code)
    assert codes.count(200) <= 1 and all(c in (200, 401) for c in codes)


def test_a_recovery_code_is_redeemed_once_under_concurrency(aw):
    aw.new_tenant("ta")
    user, _ = aw.make_user("ta")
    codes = mfa_mod.new_recovery_codes(3)
    repo = aw.tctx("ta", user.id)
    ref = SecretRef(backend="env", name=f"T{uuid4().hex[:8]}", scope=aw.tenant_ids["ta"])
    repo.local_users.set_mfa(user.id, ref, True, [mfa_mod.hash_recovery_code(c) for c in codes])
    wanted = mfa_mod.hash_recovery_code(codes[1])
    results = _race(5, lambda: aw.tctx("ta", user.id).local_users.consume_recovery_code(user.id, wanted))
    assert results.count(True) == 1
    assert len(aw.tctx("ta").local_users.get(user.id).mfa.recovery_hashes) == 2
    assert repo.local_users.consume_recovery_code(user.id, wanted) is False


# -- one-time passwords --------------------------------------------------------------------------------------------

def test_admin_set_one_time_password_expires_after_24_hours(aw):
    aw.new_tenant("ta")
    admin, admin_pw = aw.make_user("ta", role="admin")
    h = aw.bearer(aw.full_login("ta", admin.username, admin_pw))
    made = [aw.client.post("/v1/auth/users", headers=h, json={"username": f"n-{uuid4().hex[:6]}", "role": "viewer"})
            .json() for _ in range(2)]
    for body in made:
        stored = aw.tctx("ta").local_users.get(body["id"])
        assert timedelta(hours=23) < stored.password_expires_at - aw.clock() <= timedelta(hours=24)
    # a password the user chose has no expiry
    chosen = made[1]
    step = aw.login("ta", chosen["username"], chosen["one_time_password"], new_password="a-chosen-long-password-9")
    assert step.json()["step"] == "complete"
    assert aw.tctx("ta").local_users.get(chosen["id"]).password_expires_at is None
    # the unused one-time password stops working after 24 hours
    pending = made[0]
    assert aw.login("ta", pending["username"], pending["one_time_password"]).json() == {
        "step": "password_change_required"}
    aw.clock.advance(24 * 3600 + 1)
    assert aw.login("ta", pending["username"], pending["one_time_password"]).status_code == 401
    assert aw.login("ta", chosen["username"], "a-chosen-long-password-9").json()["step"] == "complete"


# -- client address behind a proxy ---------------------------------------------------------------------------------

def test_forwarded_for_is_used_only_from_a_trusted_proxy(mem):  # noqa: F811
    s = mem.services
    assert s.client_address("10.0.0.5", "203.0.113.9") == "10.0.0.5"  # no trusted proxies configured
    s.trusted_proxies = parse_trusted_proxies("10.0.0.0/8, ::1, not-an-ip")
    assert s.client_address("10.0.0.5", "203.0.113.9") == "203.0.113.9"
    assert s.client_address("10.0.0.5", "198.51.100.1, 203.0.113.9, 10.1.1.1") == "203.0.113.9"
    assert s.client_address("192.0.2.7", "203.0.113.9") == "192.0.2.7"  # untrusted peer: header ignored
    assert s.client_address("10.0.0.5", "garbage") == "10.0.0.5"
    assert s.client_address("10.0.0.5", None) == "10.0.0.5"


# -- external key cache ----------------------------------------------------------------------------------------------

def test_key_cache_refreshes_on_an_unknown_kid_at_most_once_per_interval_and_caches_failures():
    now = [1000.0]
    cache = KeyCache(ttl=300, clock=lambda: now[0], refresh_interval=30, failure_ttl=15)
    calls = []
    keys = [[{"kid": "k1"}], [{"kid": "k1"}, {"kid": "k2"}]]

    def fetch():
        calls.append(1)
        return keys[min(len(calls) - 1, 1)]

    assert cache.get("r", fetch, "k1") == keys[0] and len(calls) == 1
    assert cache.get("r", fetch, "k2") == keys[0] and len(calls) == 1  # inside the refresh interval
    now[0] += 31
    assert cache.get("r", fetch, "k2") == keys[1] and len(calls) == 2  # unknown kid: refetched
    assert cache.get("r", fetch, "k3") == keys[1] and len(calls) == 2

    def broken():
        calls.append(1)
        raise SsrfError("down")

    with pytest.raises(SsrfError):
        cache.get("other", broken)
    count = len(calls)
    with pytest.raises(SsrfError):
        cache.get("other", broken)
    assert len(calls) == count  # failure cached
    now[0] += 16
    with pytest.raises(SsrfError):
        cache.get("other", broken)
    assert len(calls) == count + 1


# -- signing keys ----------------------------------------------------------------------------------------------------

def test_overlap_is_never_shorter_than_the_access_token_lifetime(mem):  # noqa: F811
    manager = SigningKeyManager(mem.repo.platform.signing_keys, mem.store, mem.clock, mem.signing_ref,
                                dev_mode=True, overlap_seconds=60, access_ttl_seconds=900)
    assert manager._overlap == timedelta(seconds=900)


def test_a_replica_on_an_older_reference_does_not_undo_a_rotation(mem):  # noqa: F811
    old = mem.services.signer
    old.ensure()
    new_ref = SecretRef(backend="env", name="DPE_TEST_NEWER_KEY", scope="platform")
    mem.backend.values[new_ref.name] = generate_rsa_pem()
    mem.clock.advance(1)
    newer = SigningKeyManager(mem.repo.platform.signing_keys, mem.store, mem.clock, new_ref, dev_mode=True)
    newer.ensure()
    active = [k for k in mem.repo.platform.signing_keys.list() if k.status == "active"]
    assert [k.secret_ref for k in active] == [new_ref]
    old.ensure()  # the stale replica
    active = [k for k in mem.repo.platform.signing_keys.list() if k.status == "active"]
    assert [k.secret_ref for k in active] == [new_ref]


def test_public_jwks_is_cached_briefly_and_sign_survives_a_secret_outage(mem):  # noqa: F811
    signer = mem.services.signer
    first = signer.public_jwks()
    reads = []
    original = mem.store.read
    mem.store.read = lambda ref, scope: (reads.append(ref), original(ref, scope))[1]
    assert signer.public_jwks() == first and reads == []
    token = signer.sign({"iss": "i", "aud": "a", "sub": "s", "exp": 4102444800})
    mem.store.read = lambda ref, scope: (_ for _ in ()).throw(RuntimeError("backend down"))
    assert signer.sign({"iss": "i", "aud": "a", "sub": "s", "exp": 4102444800}) and token
    mem.store.read = original
