from __future__ import annotations

import time
import pyotp
from auth_world import aw  # noqa: F401

GENERIC = {"code": "unauthorized", "message": "Invalid or missing credential"}


def _enrol(aw, tenant, user, password):
    step = aw.login(tenant, user.username, password).json()
    assert step["step"] == "mfa_enrol" and "access_token" not in step and "refresh_token" not in step
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]})
    assert enrol.status_code == 200
    secret = enrol.json()["secret"]
    assert enrol.json()["otpauth_uri"].startswith("otpauth://totp/") and "issuer=DPE" in enrol.json()["otpauth_uri"]
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": aw.totp(secret)})
    return secret, done


def test_admin_gets_no_token_until_totp_is_enrolled_and_verified(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    bad = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": "x.y.z", "code": "123456"})
    assert bad.status_code == 401
    step = aw.login("ta", admin.username, password).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    wrong = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": "000000"})
    assert wrong.status_code == 401 and "access_token" not in wrong.text
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": aw.totp(enrol["secret"])})
    assert done.status_code == 200
    body = done.json()
    assert body["step"] == "complete" and body["access_token"] and len(body["recovery_codes"]) == 10
    assert aw.client.get("/v1/me", headers=aw.bearer(body)).json()["role"] == "admin"
    user = aw.tctx("ta").local_users.get(admin.id)
    assert user.mfa.totp_enrolled and user.mfa.totp_ref is not None and len(user.mfa.recovery_hashes) == 10
    assert enrol["secret"] not in user.model_dump_json()  # only a reference is stored
    assert not any(c in user.model_dump_json() for c in body["recovery_codes"])
    assert aw.backend.values[user.mfa.totp_ref.name] == enrol["secret"]


def test_step_tokens_are_not_bearer_tokens_and_access_tokens_are_not_step_tokens(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    step = aw.login("ta", admin.username, password).json()
    assert aw.client.get("/v1/me", headers={"Authorization": f"Bearer {step['mfa_token']}"}).status_code == 401
    secret, done = _enrol(aw, "ta", admin, password)
    access = done.json()["access_token"]
    assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": access, "code": aw.totp(secret)}).status_code == 401
    assert aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": access}).status_code == 401


def test_second_login_needs_a_code_and_a_replayed_code_is_rejected(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    secret, _ = _enrol(aw, "ta", admin, password)
    step = aw.login("ta", admin.username, password).json()
    assert step["step"] == "mfa_required" and "access_token" not in step
    # the code used to enrol is still inside its time step: a replay is refused
    replay = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": aw.totp(secret)})
    assert replay.status_code == 401
    # the next step's code is accepted (one step of drift is allowed) and cannot be used twice
    nxt = pyotp.TOTP(secret).at(aw.clock().timestamp() + 30)
    ok = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": nxt})
    assert ok.status_code == 200 and "recovery_codes" not in ok.json()
    again = aw.login("ta", admin.username, password).json()
    assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": nxt}).status_code == 401
    # a code two steps away is refused
    far = pyotp.TOTP(secret).at(aw.clock().timestamp() + 90)
    assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": far}).status_code == 401


def test_recovery_code_works_once(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    _, done = _enrol(aw, "ta", admin, password)
    code = done.json()["recovery_codes"][0]
    step = aw.login("ta", admin.username, password).json()
    used = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "recovery_code": code})
    assert used.status_code == 200 and used.json()["step"] == "complete"
    assert len(aw.tctx("ta").local_users.get(admin.id).mfa.recovery_hashes) == 9
    step = aw.login("ta", admin.username, password).json()
    again = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "recovery_code": code})
    assert again.status_code == 401
    wrong = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "recovery_code": "aaaaaaaaaa-bbbbbbbbbb"})
    assert wrong.status_code == 401


def test_wrong_codes_slow_the_account_down_without_locking_it(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    _enrol(aw, "ta", admin, password)
    step = aw.login("ta", admin.username, password).json()
    for _ in range(5):
        assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": "000000"}).status_code == 401
    assert aw.tctx("ta").local_users.get(admin.id).locked_until is None
    slowed = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": "000000"})
    assert slowed.status_code == 429 and int(slowed.headers["retry-after"]) >= 1
    aw.clock.advance(1000)
    assert aw.login("ta", admin.username, password).json()["step"] == "mfa_required"


def test_optional_mfa_for_a_non_admin_with_a_session(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="viewer")
    body = aw.login("ta", user.username, password).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(body))
    assert enrol.status_code == 200
    done = aw.client.post("/v1/auth/mfa/verify", json={"code": aw.totp(enrol.json()["secret"])}, headers=aw.bearer(body))
    assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
    assert aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(body)).status_code == 409
    assert aw.login("ta", user.username, password).json()["step"] == "mfa_required"
    assert aw.client.post("/v1/auth/mfa/enroll", json={}).status_code == 401
def test_a_correct_password_does_not_reset_second_factor_failures(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    admin, password = aw.make_user("ta", role="admin")
    _enrol(aw, "ta", admin, password)
    step = aw.login("ta", admin.username, password).json()
    for _ in range(5):
        assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": step["mfa_token"], "code": "000000"}).status_code == 401
    # wait out the 1 s delay in real time (moving the test clock would make the new step token "not yet valid")
    time.sleep(1.2)
    again = aw.login("ta", admin.username, password).json()  # correct password, new login
    assert again["step"] == "mfa_required"
    assert aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": "000000"}).status_code == 401
    slowed = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": "000000"})
    assert slowed.status_code == 429
