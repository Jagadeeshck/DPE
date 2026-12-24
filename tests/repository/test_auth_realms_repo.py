"""Repository contract 1.9.0 (migration 0009): authentication realms, role mappings, local users, refresh-token
families and signing keys. Runs against the in-memory and PostgreSQL implementations."""

from __future__ import annotations
import secrets
from datetime import datetime, timedelta, timezone
import pytest
from dpe.tenancy import TenantStatus
from dpe_store import ConflictError, StoreError, TenantSuspendedError
from dpe_store.models import SecretRef


def _hash() -> str:
    return "h-" + secrets.token_hex(16)


def _future() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=1)


def _audited(t, fn):
    before = len(t.audit.list())
    result = fn()
    return result, len(t.audit.list()) - before


def _oidc(issuer: str | None = None, audience: str = "dpe-api") -> dict:
    return {"issuer": issuer or f"https://idp-{secrets.token_hex(4)}.example.test", "audience": audience}


def test_realm_crud_ordering_and_audit(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    first, events = _audited(t, lambda: t.realms.create("native", "local"))
    assert events == 1 and first.order == 0 and first.tenant_id == ctx_a.tenant_id
    second = t.realms.create("oidc", "corp", _oidc())
    third = t.realms.create("jwt", "svc", _oidc(audience="svc"))
    assert [r.name for r in t.realms.list()] == ["local", "corp", "svc"]
    ok, events = _audited(t, lambda: t.realms.reorder([third.id, second.id]))
    assert ok is True and events == 1
    assert [r.name for r in t.realms.list()] == ["svc", "corp", "local"]
    updated, events = _audited(t, lambda: t.realms.update(second.id, enabled=False))
    assert events == 1 and updated.enabled is False and t.realms.get(second.id).enabled is False
    deleted, events = _audited(t, lambda: t.realms.delete(first.id))
    assert deleted is True and events == 1 and t.realms.get(first.id) is None
    assert t.realms.delete(first.id) is False
    with pytest.raises(ValueError):
        t.realms.update(second.id, type="native")


def test_realm_name_unique_per_tenant_case_insensitive(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    t.realms.create("native", "Local")
    with pytest.raises(ConflictError):
        t.realms.create("native", "local")
    other = repo.for_tenant(ctx_b)
    assert other.realms.create("native", "local").tenant_id == ctx_b.tenant_id


def test_binding_conflict_across_tenants_is_generic(repo, ctx_a, ctx_b):
    t, other = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
    config = _oidc(f"https://Idp-{secrets.token_hex(4)}.Example.test/realm")
    t.realms.create("oidc", "corp", config)
    for realm_type in ("oidc", "jwt"):
        with pytest.raises(ConflictError) as err:
            other.realms.create(realm_type, f"x-{realm_type}", {**config, "issuer": config["issuer"].lower()})
        message = str(err.value).lower()
        assert ctx_a.tenant_id.lower() not in message and ctx_b.tenant_id.lower() not in message
        assert "corp" not in message and "tenant-a" not in message
    assert other.realms.list() == []
    free = other.realms.create("oidc", "same-issuer-other-audience", {**config, "audience": "other"})
    with pytest.raises(ConflictError):
        other.realms.update(free.id, config=config)
    assert other.realms.get(free.id).config["audience"] == "other"
    t.realms.update(t.realms.list()[0].id, enabled=False)  # an update of the owner never conflicts with itself


def test_platform_realms_and_binding_lookup(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    config = _oidc()
    realm = t.realms.create("oidc", "corp", config)
    found = repo.platform.realms.find_by_binding(config["issuer"].upper(), config["audience"])
    assert found is not None and found.id == realm.id and found.tenant_id == ctx_a.tenant_id
    assert repo.platform.realms.find_by_binding(config["issuer"], "other") is None
    assert [r.id for r in repo.platform.realms.list_for_tenant(ctx_a.tenant_id)] == [realm.id]
    assert repo.platform.realms.list_for_tenant(ctx_b.tenant_id) == []
    native = t.realms.create("native", "local")
    assert repo.platform.realms.find_by_binding(*[native.config.get("issuer", ""), ""]) is None
    name = "operators-" + secrets.token_hex(4)
    platform = repo.platform.realms.create_platform("oidc", name, _oidc())
    assert platform.tenant_id is None and platform.id in [r.id for r in repo.platform.realms.list_platform()]
    with pytest.raises(ConflictError):
        repo.platform.realms.create_platform("oidc", name, _oidc())
    with pytest.raises(ConflictError):
        repo.platform.realms.create_platform("jwt", "dup", config)
    assert platform.id not in [r.id for r in t.realms.list()] and t.realms.get(platform.id) is None
    assert t.realms.update(platform.id, enabled=False) is None and t.realms.delete(platform.id) is False


def test_realm_config_holds_references_only(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    with pytest.raises(ValueError):
        t.realms.create("oidc", "bad", {**_oidc(), "client_secret": "plain-text-value"})
    foreign = SecretRef(backend="aws-secretsmanager", name="dpe/x", scope=ctx_b.tenant_id).model_dump()
    with pytest.raises(StoreError):
        t.realms.create("oidc", "foreign", {**_oidc(), "client_secret": foreign})
    own = SecretRef(backend="aws-secretsmanager", name="dpe/x", scope=ctx_a.tenant_id).model_dump()
    assert t.realms.create("oidc", "ok", {**_oidc(), "client_secret": own}).config["client_secret"] == own


def test_cross_tenant_realm_and_mapping_look_missing(repo, ctx_a, ctx_b):
    t, other = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
    realm = t.realms.create("native", "local")
    second = t.realms.create("native", "second")
    mapping = t.role_mappings.create("admins", ["admin"], {"field": {"name": "realm", "equals": "local"}})
    assert other.realms.get(realm.id) is None and other.realms.update(realm.id, enabled=False) is None
    assert other.realms.delete(realm.id) is False and other.realms.reorder([realm.id, second.id]) is False
    assert other.realms.list() == []
    assert other.role_mappings.get(mapping.id) is None and other.role_mappings.update(mapping.id, enabled=False) is None
    assert other.role_mappings.delete(mapping.id) is False and other.role_mappings.list() == []
    assert t.realms.get(realm.id).enabled is True and t.role_mappings.get(mapping.id).enabled is True
    before = [r.id for r in t.realms.list()]
    assert t.realms.reorder([second.id, "not-a-uuid"]) is False and [r.id for r in t.realms.list()] == before


def test_role_mapping_crud_validation_and_audit(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    rules = {"field": {"name": "claims.groups", "any_of": ["ops"]}}
    mapping, events = _audited(t, lambda: t.role_mappings.create("ops", ["builder", "builder"], rules))
    assert events == 1 and mapping.roles == ["builder"] and mapping.rules == rules
    with pytest.raises(ConflictError):
        t.role_mappings.create("OPS", ["viewer"], rules)
    for roles in ([], ["root"], "admin"):
        with pytest.raises(ValueError):
            t.role_mappings.create("x", roles, rules)
    updated, events = _audited(t, lambda: t.role_mappings.update(mapping.id, roles=["admin"], enabled=False))
    assert events == 1 and updated.roles == ["admin"] and updated.enabled is False
    with pytest.raises(ValueError):
        t.role_mappings.update(mapping.id, tenant_id="x")
    removed, events = _audited(t, lambda: t.role_mappings.delete(mapping.id))
    assert removed is True and events == 1 and t.role_mappings.list() == []


def test_local_user_lifecycle_and_audit(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    user, events = _audited(t, lambda: t.local_users.create("Alice", "alice@example.test", _hash()))
    assert events == 1 and user.status == "active" and user.mfa.totp_enrolled is False
    assert t.local_users.get_by_username("alice").id == user.id
    with pytest.raises(ConflictError):
        t.local_users.create("ALICE", "other@example.test", _hash())
    assert repo.for_tenant(ctx_b).local_users.create("alice", "a@example.test", _hash()).tenant_id == ctx_b.tenant_id
    failed, events = _audited(t, lambda: t.local_users.record_failure(user.id))
    assert events == 1 and failed.failed_attempts == 1
    assert t.local_users.record_failure(user.id).failed_attempts == 2
    until = _future()
    locked, events = _audited(t, lambda: t.local_users.lock(user.id, until))
    assert events == 1 and locked.locked_until == until
    ok, events = _audited(t, lambda: t.local_users.record_success(user.id))
    assert events == 1 and ok.failed_attempts == 0 and ok.locked_until is None and ok.last_login_at is not None
    t.local_users.record_failure(user.id)
    new_hash = _hash()
    changed, events = _audited(t, lambda: t.local_users.update_password(user.id, new_hash, True))
    assert events == 1 and changed.password_hash == new_hash and changed.must_change_password is True
    assert changed.failed_attempts == 0 and changed.locked_until is None
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/totp/alice", scope=ctx_a.tenant_id)
    mfa, events = _audited(t, lambda: t.local_users.set_mfa(user.id, ref, True, [_hash(), _hash()]))
    assert (
        events == 1 and mfa.mfa.totp_enrolled is True and mfa.mfa.totp_ref == ref and len(mfa.mfa.recovery_hashes) == 2
    )
    with pytest.raises(StoreError):
        t.local_users.set_mfa(user.id, SecretRef(backend="env", name="x", scope=ctx_b.tenant_id), True, [])
    disabled, events = _audited(t, lambda: t.local_users.set_status(user.id, "disabled"))
    assert events == 1 and disabled.status == "disabled"
    with pytest.raises(ValueError):
        t.local_users.set_status(user.id, "gone")
    assert [u.username for u in t.local_users.list()] == ["Alice"]
    assert t.audit.first_broken_link() is None


def test_audit_never_holds_hashes_or_password_material(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    password_hash, token_hash, recovery = _hash(), _hash(), _hash()
    user = t.local_users.create("bob", "bob@example.test", password_hash)
    t.local_users.set_mfa(user.id, None, True, [recovery])
    t.auth_sessions.create_family(user.id, "realm", token_hash, _future())
    dump = repr([e.model_dump(mode="json") for e in t.audit.list()])
    assert password_hash not in dump and token_hash not in dump and recovery not in dump


def test_cross_tenant_local_user_and_session_look_missing(repo, ctx_a, ctx_b):
    t, other = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
    user = t.local_users.create("carol", "c@example.test", _hash())
    session = t.auth_sessions.create_family(user.id, "r1", _hash(), _future())
    assert other.local_users.get(user.id) is None and other.local_users.get_by_username("carol") is None
    assert other.local_users.list() == []
    for call in (
        lambda: other.local_users.update_password(user.id, _hash()),
        lambda: other.local_users.record_failure(user.id),
        lambda: other.local_users.record_success(user.id),
        lambda: other.local_users.lock(user.id, _future()),
        lambda: other.local_users.set_mfa(user.id, None, True, []),
        lambda: other.local_users.set_status(user.id, "disabled"),
    ):
        assert call() is None
    assert other.auth_sessions.get_by_hash(session.current_token_hash) is None
    assert other.auth_sessions.rotate(session.current_token_hash, _hash()) == ("unknown", None)
    assert other.auth_sessions.revoke_family(session.id) is False and other.auth_sessions.revoke_user(user.id) == 0
    assert t.local_users.get(user.id).failed_attempts == 0 and t.auth_sessions.get_by_hash(session.current_token_hash)


def test_session_rotation_and_reuse_revokes_the_family(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    h1, h2, h3 = _hash(), _hash(), _hash()
    family = t.auth_sessions.create_family("u1", "r1", h1, _future())
    assert family.family_id == family.id and t.auth_sessions.get_by_hash(h1).id == family.id
    result, session = t.auth_sessions.rotate(h1, h2)
    assert result == "ok" and session.current_token_hash == h2 and session.previous_hashes == [h1]
    assert t.auth_sessions.get_by_hash(h1) is None and t.auth_sessions.get_by_hash(h2).id == family.id
    assert t.auth_sessions.rotate(h2, h3)[0] == "ok"
    (result, revoked), events = _audited(t, lambda: t.auth_sessions.rotate(h1, _hash()))
    assert result == "reuse" and revoked.status == "revoked" and revoked.revoked_reason == "reuse" and events == 1
    assert t.auth_sessions.rotate(h3, _hash()) == ("unknown", None)
    assert t.auth_sessions.rotate(_hash(), _hash()) == ("unknown", None)


def test_session_expiry_revoke_family_and_revoke_user(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    h = _hash()
    t.auth_sessions.create_family("u1", "r1", h, datetime.now(timezone.utc) - timedelta(seconds=1))
    assert t.auth_sessions.rotate(h, _hash()) == ("unknown", None)
    a, b = _hash(), _hash()
    one = t.auth_sessions.create_family("u2", "r1", a, _future())
    t.auth_sessions.create_family("u2", "r1", b, _future())
    other_user = t.auth_sessions.create_family("u3", "r1", _hash(), _future())
    ok, events = _audited(t, lambda: t.auth_sessions.revoke_family(one.id))
    assert ok is True and events == 1 and t.auth_sessions.rotate(a, _hash()) == ("unknown", None)
    revoked, events = _audited(t, lambda: t.auth_sessions.revoke_user("u2", "password_changed"))
    assert revoked == 1 and events == 1 and t.auth_sessions.rotate(b, _hash()) == ("unknown", None)
    assert t.auth_sessions.revoke_user("u2") == 0
    assert t.auth_sessions.get_by_hash(other_user.current_token_hash) is not None


def test_suspended_tenant_cannot_write(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    realm = t.realms.create("native", "local")
    user = t.local_users.create("dave", "d@example.test", _hash())
    family = t.auth_sessions.create_family(user.id, realm.id, _hash(), _future())
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    for call in (
        lambda: t.realms.create("native", "x"),
        lambda: t.realms.update(realm.id, enabled=False),
        lambda: t.realms.delete(realm.id),
        lambda: t.realms.reorder([realm.id]),
        lambda: t.role_mappings.create("m", ["viewer"], {}),
        lambda: t.local_users.create("eve", "e@example.test", _hash()),
        lambda: t.local_users.record_failure(user.id),
        lambda: t.auth_sessions.rotate(_hash(), _hash()),
        lambda: t.auth_sessions.revoke_family(family.id),
        lambda: t.auth_sessions.create_family(user.id, realm.id, _hash(), _future()),
    ):
        with pytest.raises(TenantSuspendedError):
            call()
    assert t.realms.get(realm.id) is not None and t.local_users.get(user.id) is not None


def test_signing_keys_are_platform_level(repo):
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/platform/signing/k1", scope="platform")
    now = datetime.now(timezone.utc)
    kid = "k-" + secrets.token_hex(4)
    key = repo.platform.signing_keys.create(kid, ref, now, now + timedelta(days=30))
    assert key.status == "active" and repo.platform.signing_keys.get_by_kid(kid).secret_ref == ref
    with pytest.raises(ConflictError):
        repo.platform.signing_keys.create(kid, ref, now)
    with pytest.raises(StoreError):
        repo.platform.signing_keys.create("k-other", SecretRef(backend="env", name="x", scope="some-tenant"), now)
    retiring = repo.platform.signing_keys.set_status(kid, "retiring", now + timedelta(days=1))
    assert retiring.status == "retiring" and retiring.retire_after is not None
    assert kid in [k.kid for k in repo.platform.signing_keys.list()]
    assert repo.platform.signing_keys.set_status("missing", "retired") is None
    with pytest.raises(ValueError):
        repo.platform.signing_keys.set_status(kid, "bogus")


def test_tenant_repo_hash_chain_survives_realm_mutations(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    realm = t.realms.create("native", "local")
    t.realms.update(realm.id, enabled=False)
    t.realms.delete(realm.id)
    assert t.audit.first_broken_link() is None
    assert [e.action for e in t.audit.list()][-3:] == ["auth_realm.created", "auth_realm.updated", "auth_realm.deleted"]
