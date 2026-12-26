"""Task 22.15: MFA is optional for Tenant users, removable from the profile, and required by Tenant policy."""
from __future__ import annotations
import os
import stat
from dpe.secrets import LocalFileSecretBackend, SecretBackendUnavailable, SecretResolver, SecretScopeError
from dpe.tenancy import TenantStatus
from dpe_api.auth_realms.secret_store import LocalFileSecretWriter, SecretStore
from dpe_api.auth_realms.tokens import SigningKeyManager
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE
from auth_world import aw  # noqa: F401


def _enrolled_session(aw, tenant, role="admin"):
    user, password = aw.make_user(tenant, role=role)
    body = aw.login(tenant, user.username, password).json()
    assert body["step"] == "complete"  # no forced enrolment, admins included
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={}, headers=aw.bearer(body)).json()
    done = aw.client.post("/v1/auth/mfa/verify", json={"code": aw.totp(enrol["secret"])}, headers=aw.bearer(body))
    return user, password, enrol["secret"], done.json()


def test_an_admin_gets_a_token_without_mfa_and_can_enrol_and_remove_it_from_the_profile(aw):
    aw.new_tenant("ta")
    user, password, secret, done = _enrolled_session(aw, "ta")
    body = aw.login("ta", user.username, password).json()
    assert body["step"] == "mfa_required"
    first_code = {"mfa_token": body["mfa_token"], "recovery_code": done["recovery_codes"][0]}
    session = aw.client.post("/v1/auth/mfa/verify", json=first_code).json()
    headers = aw.bearer(session)
    assert aw.client.get("/v1/auth/mfa/status", headers=headers).json() == {
        "enrolled": True, "pending": False, "required_by_policy": False}
    wrong = aw.client.post("/v1/auth/mfa/disable", json={"code": "000000"}, headers=headers)
    assert wrong.status_code == 401
    ok = aw.client.post("/v1/auth/mfa/disable", json={"recovery_code": done["recovery_codes"][1]}, headers=headers)
    assert ok.status_code == 204
    assert aw.login("ta", user.username, password).json()["step"] == "complete"
    assert not aw.tctx("ta").local_users.get(user.id).mfa.totp_enrolled


def test_the_policy_blocks_removal_and_requires_enrolment_before_a_token(aw):
    aw.new_tenant("ta", {"mfa_policy": {"required_roles": ["builder"]}})
    builder, password = aw.make_user("ta", role="builder")
    step = aw.login("ta", builder.username, password).json()
    assert step["step"] == "mfa_enrol" and "access_token" not in step
    viewer, viewer_pw = aw.make_user("ta", role="viewer")
    assert aw.login("ta", viewer.username, viewer_pw).json()["step"] == "complete"
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": step["mfa_token"]}).json()
    verify = {"mfa_token": step["mfa_token"], "code": aw.totp(enrol["secret"])}
    done = aw.client.post("/v1/auth/mfa/verify", json=verify).json()
    headers = aw.bearer(done)
    assert aw.client.get("/v1/auth/mfa/status", headers=headers).json()["required_by_policy"] is True
    denied = aw.client.post("/v1/auth/mfa/disable", json={"recovery_code": done["recovery_codes"][0]}, headers=headers)
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == "mfa_required_by_policy"


def test_a_platform_operator_always_needs_mfa(aw):
    username, password = aw.ensure_platform_admin()
    body = aw.client.post("/v1/auth/platform/login", json={"username": username, "password": password}).json()
    assert body["step"] == "mfa_enrol" and "access_token" not in body


def test_an_unknown_tenant_looks_like_a_wrong_password(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta")
    sent = {"username": user.username, "password": password, "tenant": "no-such-tenant"}
    unknown = aw.client.post("/v1/auth/login", json=sent)
    wrong = aw.login("ta", user.username, "not-the-password-at-all")
    assert unknown.status_code == wrong.status_code == 401 and unknown.json() == wrong.json()


def test_mfa_routes_are_tenant_bound_and_a_suspended_tenant_cannot_change_mfa(aw):
    aw.new_tenant("ta")
    aw.new_tenant("tb")
    user_a, _, _, done_a = _enrolled_session(aw, "ta")
    user_b, pw_b = aw.make_user("tb", role="viewer")
    body_b = aw.login("tb", user_b.username, pw_b).json()
    # the caller's own record only: a body or query tenant id changes nothing
    other = aw.tenant_ids["ta"]
    assert aw.client.get(f"/v1/auth/mfa/status?tenant_id={other}", headers=aw.bearer(body_b)).status_code == 403
    assert aw.client.get("/v1/auth/mfa/status", headers=aw.bearer(body_b)).json()["enrolled"] is False
    sent = {"tenant_id": other, "recovery_code": done_a["recovery_codes"][0]}
    mismatch = aw.client.post("/v1/auth/mfa/disable", json=sent, headers=aw.bearer(body_b))
    assert mismatch.status_code == 403
    assert aw.tctx("ta").local_users.get(user_a.id).mfa.totp_enrolled
    aw.repo.platform.tenants.set_status(aw.tenant_ids["tb"], TenantStatus.suspended)
    denied = aw.client.post("/v1/auth/mfa/disable", json={"code": "000000"}, headers=aw.bearer(body_b))
    assert denied.status_code == 403


def _local_store(backend):
    resolver = SecretResolver({"local-file": backend}, name_prefixes={"local-file": "dpe/tenants/{tenant_id}/"})
    return SecretStore(resolver, {"local-file": LocalFileSecretWriter(backend)}, "local-file")


def test_the_local_file_backend_stores_sign_in_secrets_as_private_files(tmp_path):
    backend = LocalFileSecretBackend(str(tmp_path))
    store = _local_store(backend)
    ref = store.ref_for("tenant-1", "totp", "user-1")
    assert ref.backend == "local-file" and ref.name == "dpe/tenants/tenant-1/auth/totp/user-1"
    store.write(ref, "JBSWY3DPEHPK3PXP")
    store.write(ref, "NEWSECRETVALUE234")
    assert store.read(ref, "tenant-1").reveal() == "NEWSECRETVALUE234"
    path = tmp_path / "tenants" / "tenant-1" / "auth" / "totp" / "user-1"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and "NEWSECRET" not in repr(store.read(ref, "tenant-1"))
    assert [p.name for p in path.parent.iterdir()] == ["user-1"]  # no temp file left behind
    other = store.ref_for("tenant-2", "totp", "user-1")
    try:
        store.read(ref.model_copy(update={"scope": "tenant-2"}), "tenant-2")
        raise AssertionError("a reference of another tenant must not resolve")
    except Exception as exc:
        assert "NEWSECRET" not in str(exc)
    assert other.scope == "tenant-2"
    bad_names = ("dpe/tenants/tenant-1/kibana-signal-token", "dpe/tenants/tenant-1/auth/../x",
                 "dpe/tenants/tenant-1/auth/")
    for bad in bad_names:
        try:
            backend.fetch_for_tenant(bad, "tenant-1")
            raise AssertionError(bad)
        except (SecretScopeError, SecretBackendUnavailable):
            pass


def test_the_signing_key_is_created_once_on_the_local_file_backend(tmp_path):
    from dpe_store import InMemoryRepository
    backend = LocalFileSecretBackend(str(tmp_path))
    store = _local_store(backend)
    repo = InMemoryRepository()
    first = SigningKeyManager(repo.platform.signing_keys, store)
    first.ensure()
    kids = [k.kid for k in repo.platform.signing_keys.list()]
    assert len(kids) == 1
    again = SigningKeyManager(repo.platform.signing_keys, store)
    again.ensure()
    assert [k.kid for k in repo.platform.signing_keys.list()] == kids
    assert store.ref_for(PLATFORM_SECRET_SCOPE, "signing-key", "primary").name == (
        "dpe/tenants/platform/auth/signing-key/primary")


def test_the_mfa_policy_setting_is_validated_and_the_task_22_11_setting_still_counts():
    import pytest

    from dpe_store.models_ext import mfa_policy_roles, validate_mfa_policy

    assert validate_mfa_policy({"required_roles": ["admin", "admin", "builder"]}) == {
        "required_roles": ["admin", "builder"]}
    for bad in ({"required_roles": ["root"]}, {"required_roles": "admin"}, {"roles": []}, []):
        with pytest.raises(ValueError):
            validate_mfa_policy(bad)
    assert mfa_policy_roles({}) == frozenset()
    assert mfa_policy_roles({"mfa_required_roles": ["builder"]}) == {"builder"}
def test_removing_mfa_revokes_the_other_sessions_keeps_the_current_one_and_audits(aw):
    aw.new_tenant("ta")
    user, password, secret, done = _enrolled_session(aw, "ta")
    first = aw.client.post("/v1/auth/mfa/verify", json={
        "mfa_token": aw.login("ta", user.username, password).json()["mfa_token"],
        "recovery_code": done["recovery_codes"][0]}).json()
    other = aw.client.post("/v1/auth/mfa/verify", json={
        "mfa_token": aw.login("ta", user.username, password).json()["mfa_token"],
        "recovery_code": done["recovery_codes"][1]}).json()
    assert aw.client.get("/v1/auth/mfa/status", headers=aw.bearer(other)).status_code == 200
    removed = aw.client.post("/v1/auth/mfa/disable", json={"recovery_code": done["recovery_codes"][2]},
                             headers=aw.bearer(first))
    assert removed.status_code == 204
    assert aw.client.get("/v1/auth/mfa/status", headers=aw.bearer(other)).status_code == 401
    assert aw.client.get("/v1/auth/mfa/status", headers=aw.bearer(first)).status_code == 200
    events = [e for e in aw.tctx("ta").audit.list() if e.action == "auth.mfa_removed"]
    assert len(events) == 1 and secret not in str(events[0]) and done["recovery_codes"][2] not in str(events[0])
def test_a_platform_operator_cannot_remove_their_own_totp(aw):
    import pytest
    from dpe.tenancy import Role
    from dpe_api.auth_realms.login import LoginService, PolicyViolation
    from dpe_api.auth_realms.realms import system_ctx
    from dpe.tenancy import DEFAULT_TENANT_ID
    username, password = aw.ensure_platform_admin()
    body = aw.client.post("/v1/auth/platform/login", json={"username": username, "password": password}).json()
    enrol = aw.client.post("/v1/auth/mfa/enroll", json={"mfa_token": body["mfa_token"]}).json()
    done = aw.client.post("/v1/auth/mfa/verify", json={"mfa_token": body["mfa_token"], "code": aw.totp(enrol["secret"])})
    assert done.status_code == 200
    tenant = aw.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    repo = aw.repo.for_tenant(system_ctx(tenant))
    user = repo.local_users.get_by_username(username)
    service = LoginService(aw.services)
    assert service.mfa_status(tenant, user, Role.admin, True)["required_by_policy"] is True
    with pytest.raises(PolicyViolation) as err:
        service.disable_mfa("-", tenant, user, Role.admin, None, done.json()["recovery_codes"][0], platform=True)
    assert err.value.code == "mfa_required_by_policy"
    assert repo.local_users.get(user.id).mfa.totp_enrolled
