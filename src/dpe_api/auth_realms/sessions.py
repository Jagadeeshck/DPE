"""Is this DPE-issued session still allowed? One function decides for access tokens (every request) and refresh.

A session is live when all of these hold, read from the repository (a positive answer is cached for at most
``SessionCache.ttl`` seconds, 30 by default; anything that ends sessions in this process clears the cache):
- the refresh-token family is active and not expired, and belongs to the user in the token;
- the user is active and not locked;
- the native realm of the session is enabled (platform realm for operators) and the tenant's ``native_login`` mode
  still allows it: ``disabled`` allows nobody, ``break_glass_only`` only the listed break-glass users; a platform
  session needs a listed operator;
- the key that signed the family's latest access token is still published (a rotated-away key ends its sessions).
When a policy check fails the family is revoked and the revocation is audited, so the session cannot come back
if the policy is relaxed again.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dpe.tenancy import Role
from dpe_store.memory import TenantSuspendedError
from dpe_store.models_ext import mfa_policy_roles, native_login_mode

from .realms import system_ctx
from .services import RealmServices


class SessionInvalid(Exception):
    """The session is not live. Carries no detail by design."""


@dataclass(frozen=True)
class LiveSession:
    session_id: str
    user: Any
    realm: Any
    mfa_verified: bool


def role_requires_mfa(tenant: Any, role: Role, platform: bool = False) -> bool:
    """MFA is optional for Tenant users. It is required for platform operators and for the roles in the Tenant
    setting ``mfa_policy.required_roles`` (empty by default)."""
    return platform or role.value in mfa_policy_roles(tenant.settings)


def mfa_required_for(tenant: Any, role: Role, platform: bool, enrolled: bool) -> bool:
    """Property 50: sign-in needs the second factor when the user is a platform operator, has enrolled MFA, or has a
    role named in the Tenant's MFA policy."""
    return enrolled or role_requires_mfa(tenant, role, platform)


def _revoke(services: RealmServices, tenant: Any, session_id: str, reason: str) -> None:
    try:
        services.repo.for_tenant(system_ctx(tenant)).auth_sessions.revoke_family(session_id, reason)
    except TenantSuspendedError:
        pass
    services.sessions.clear()


def _check(services: RealmServices, tenant: Any, session: Any, platform: bool) -> tuple[Any, Any, str | None]:
    """``(user, realm, revoke_reason)``. ``revoke_reason`` is set when the family must be revoked."""
    repo = services.repo.for_tenant(system_ctx(tenant))
    now = services.clock()
    if session.status != "active" or session.expires_at <= now:
        raise SessionInvalid()
    user = repo.local_users.get(session.user_id)
    if user is None or user.status != "active" or (user.locked_until is not None and user.locked_until > now):
        return None, None, "user_not_allowed"
    realms = (services.repo.platform.realms.list_platform() if platform else repo.realms.list())
    realm = next((r for r in realms if r.id == session.realm_id), None)
    if realm is None or realm.type != "native" or not realm.enabled:
        return user, realm, "realm_not_allowed"
    names = [str(n).lower() for n in (realm.config.get("operators" if platform else "break_glass_users") or [])]
    if platform and user.username.lower() not in names:
        return user, realm, "not_an_operator"
    if not platform:
        mode = native_login_mode(tenant.settings)
        if mode == "disabled" or (mode == "break_glass_only" and user.username.lower() not in names):
            return user, realm, "native_login_policy"
    if session.signing_kid:
        published = {k.get("kid") for k in services.signer.verification_keys()}
        if session.signing_kid not in published:
            return user, realm, "signing_key_retired"
    return user, realm, None


def load_live_session(services: RealmServices, tenant: Any, session_id: str, user_id: str, platform: bool = False,
                      use_cache: bool = True) -> LiveSession:
    """The live session, else ``SessionInvalid``. ``user_id`` is the subject of the token or the refresh family."""
    now = services.clock().timestamp()
    key = (tenant.id, session_id)
    if use_cache:
        cached = services.sessions.get(key, now)
        if cached is not None and cached.user.id == user_id:
            return cached
    session = services.repo.for_tenant(system_ctx(tenant)).auth_sessions.get(session_id)
    if session is None or session.user_id != user_id:
        raise SessionInvalid()
    user, realm, reason = _check(services, tenant, session, platform)
    if reason is not None:
        _revoke(services, tenant, session.id, reason)
        raise SessionInvalid()
    live = LiveSession(session.id, user, realm, session.mfa_verified)
    if use_cache:
        services.sessions.put(key, now, live)
    return live


def revoke_user_sessions(services: RealmServices, tenant_repo: Any, user_id: str, reason: str,
                         except_id: str | None = None) -> int:
    """Revoke every session of a user (except ``except_id``) and drop the cache, so this process stops accepting
    them at once."""
    count = tenant_repo.auth_sessions.revoke_user(user_id, reason, except_id)
    services.sessions.clear()
    return count


def revoke_tenant_native_sessions(services: RealmServices, tenant: Any, reason: str,
                                  keep: set[str] | None = None) -> int:
    """Revoke the sessions of every local user of the tenant except the user names in ``keep`` (lower case)."""
    repo = services.repo.for_tenant(system_ctx(tenant))
    total = 0
    for user in repo.local_users.list():
        if user.username.lower() not in (keep or set()):
            total += repo.auth_sessions.revoke_user(user.id, reason)
    services.sessions.clear()
    return total
