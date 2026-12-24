"""Native login, MFA, refresh, logout and password flows. Routes in ``routes.py`` only translate HTTP.

Every failed credential check ends in ``AuthFailure``, which the routes turn into one fixed 401. The code never
tells an unknown user, a wrong password, a disabled account, a locked account or a denied policy apart, and it spends
one password verification in each case (the dummy verify for the cases without a stored hash).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from dpe.tenancy import DEFAULT_TENANT_ID, Role
from dpe_api.authn import PyJwtVerifier, hash_token
from dpe_store.models_ext import native_login_mode
from dpe_store.memory import TenantSuspendedError

from . import mfa as mfa_mod
from . import passwords
from .jwks import StaticKeys
from .realms import NATIVE_REALM_NAME, ensure_tenant_realms, local_facts, system_ctx
from .role_mapping import resolve_roles
from .services import RealmServices
from .tokens import (
    PENDING_TTL_SECONDS,
    PLATFORM_AUDIENCE,
    SigningUnavailable,
    access_claims,
    new_refresh_token,
    split_refresh_token,
    tenant_audience,
)

LOCKOUT_THRESHOLD = 5
MAX_LOCK_MINUTES = 60
PLATFORM_REALM_NAME = "platform-local"
# A password someone else set (bootstrap, admin reset, host reset) must be changed within this time
ONE_TIME_PASSWORD_TTL = timedelta(hours=24)


class AuthFailure(Exception):
    """Any failed credential check. Carries no detail by design."""


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


class NotConfigured(Exception):
    """DPE_AUTH_ISSUER or the signing key is not set up."""


class PolicyViolation(Exception):
    """A new password does not meet the policy, or the request conflicts with the current state."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LoginService:
    def __init__(self, services: RealmServices) -> None:
        self.s = services

    # -- small helpers -------------------------------------------------------------------------------------------
    @property
    def repo(self) -> Any:
        return self.s.repo

    def now(self) -> datetime:
        return self.s.clock()

    def _tenant_repo(self, tenant: Any, actor_id: str = "auth-realm") -> Any:
        return self.repo.for_tenant(system_ctx(tenant, actor_id))

    def _audit(self, tenant: Any, actor_id: str, action: str, resource_id: str, metadata: dict[str, Any]) -> None:
        try:
            self._tenant_repo(tenant, actor_id).audit.append(action, "local_user", resource_id, metadata)
        except TenantSuspendedError:
            pass

    def _throttle(self, address: str, hit: bool = True) -> None:
        wait = self.s.limiter.retry_after(address)
        if wait is not None:
            raise RateLimited(wait)
        if hit:
            self.s.limiter.hit(address)

    def _need_config(self) -> None:
        if self.s.issuer is None:
            raise NotConfigured()
        try:
            self.s.signer.ensure()
        except SigningUnavailable:
            raise NotConfigured() from None

    def _audience(self, tenant: Any, platform: bool) -> str:
        return PLATFORM_AUDIENCE if platform else tenant_audience(tenant.id)

    # -- tenant, realm and user lookup (server side, never from a tenant_id field) -------------------------------
    def find_tenant(self, identifier: str | None = None, slug: str | None = None) -> Any | None:
        tenants = self.repo.platform.tenants.list()
        matches: list[Any] = []
        if slug:
            wanted = slug.strip().lower()
            matches = [t for t in tenants if str((t.settings or {}).get("slug") or t.name).lower() == wanted]
        elif identifier and "@" in identifier:
            domain = identifier.rsplit("@", 1)[1].strip().lower()
            matches = [
                t for t in tenants
                if domain and domain in [str(d).lower() for d in (t.settings or {}).get("email_domains") or []]
            ]
        return matches[0] if len(matches) == 1 else None

    def native_realm(self, tenant: Any, platform: bool) -> Any | None:
        if platform:
            platform_realms = self.repo.platform.realms.list_platform()
            return next((r for r in platform_realms if r.type == "native" and r.enabled), None)
        realms = self._tenant_repo(tenant).realms.list()
        return next((r for r in realms if r.type == "native" and r.enabled), None)

    @staticmethod
    def find_user(repo: Any, identifier: str) -> Any | None:
        user = repo.local_users.get_by_username(identifier)
        if user is not None:
            return user
        lowered = identifier.strip().lower()
        if "@" not in lowered:
            return None
        matches = [u for u in repo.local_users.list() if u.email and u.email.lower() == lowered]
        return matches[0] if len(matches) == 1 else None

    def role_of(self, tenant: Any, user: Any, realm: Any, platform: bool = False) -> Role | None:
        if platform:
            return Role.admin
        mappings = self._tenant_repo(tenant).role_mappings.list()
        return resolve_roles(mappings, local_facts(realm.name, realm.id, user))

    def is_locked(self, user: Any) -> bool:
        return user.locked_until is not None and user.locked_until > self.now()

    def _fail(self, password: str, tenant: Any | None = None, reason: str = "denied", actor: str = "unknown") -> None:
        """Burn one password verification, audit when the tenant is known, and fail."""
        passwords.verify_dummy(password)
        if tenant is not None:
            self._audit(tenant, "auth-realm", "auth.login_failed", actor, {"reason": reason})
        raise AuthFailure()

    def _count_failure(self, tenant: Any, user: Any, realm_name: str, reason: str) -> None:
        repo = self._tenant_repo(tenant, user.id)
        try:
            updated = repo.local_users.record_failure(user.id)
            if updated is not None and updated.failed_attempts >= LOCKOUT_THRESHOLD:
                minutes = min(2 ** (updated.failed_attempts - LOCKOUT_THRESHOLD), MAX_LOCK_MINUTES)
                repo.local_users.lock(user.id, self.now() + timedelta(minutes=minutes))
            repo.audit.append("auth.login_failed", "local_user", user.id, {"realm": realm_name, "reason": reason})
        except TenantSuspendedError:
            pass

    # -- password step -------------------------------------------------------------------------------------------
    def _check_password(
        self, tenant: Any | None, identifier: str, password: str, platform: bool
    ) -> tuple[Any, Any, Any]:
        """Return ``(repo, user, realm)`` for a correct password, else fail. One verification in every path."""
        if tenant is None or tenant.status.value != "active":
            self._fail(password)
        ensure_tenant_realms(self.s, tenant)
        repo = self._tenant_repo(tenant)
        realm = self.native_realm(tenant, platform)
        mode = "enabled" if platform else native_login_mode(tenant.settings)
        if realm is None or mode == "disabled":
            self._fail(password, tenant, "native_login_unavailable")
        user = self.find_user(repo, identifier)
        if user is None or user.status != "active":
            self._fail(password, tenant, "unknown_or_disabled")
        names = realm.config.get("operators" if platform else "break_glass_users") or []
        listed = [str(n).lower() for n in names]
        if platform and user.username.lower() not in listed:
            self._fail(password, tenant, "not_an_operator", user.id)
        if mode == "break_glass_only" and user.username.lower() not in listed:
            self._fail(password, tenant, "break_glass_only", user.id)
        if self.is_locked(user):
            self._fail(password, tenant, "locked", user.id)
        if (user.must_change_password and user.password_expires_at is not None
                and user.password_expires_at <= self.now()):
            self._fail(password, tenant, "one_time_password_expired", user.id)
        if not passwords.verify_password(user.password_hash, password):
            self._count_failure(tenant, user, realm.name, "bad_password")
            raise AuthFailure()
        return repo, user, realm

    def set_password(self, tenant: Any, user: Any, new_password: str, actor_id: str, must_change: bool = False,
                     action: str | None = None) -> None:
        try:
            new_hash = passwords.hash_password(new_password)
        except passwords.PasswordPolicyError as exc:
            raise PolicyViolation("weak_password", str(exc)) from None
        repo = self._tenant_repo(tenant, actor_id)
        expires = self.now() + ONE_TIME_PASSWORD_TTL if must_change else None
        repo.local_users.update_password(user.id, new_hash, must_change, expires)
        repo.auth_sessions.revoke_user(user.id, "password_changed")
        if action:
            repo.audit.append(action, "local_user", user.id, {"by": actor_id})

    # -- login ---------------------------------------------------------------------------------------------------
    def login(self, address: str, identifier: str, password: str, tenant_slug: str | None = None,
              new_password: str | None = None, platform: bool = False) -> dict[str, Any]:
        self._throttle(address)
        self._need_config()
        if platform:
            tenant = self.repo.platform.tenants.get(DEFAULT_TENANT_ID)
        else:
            tenant = self.find_tenant(identifier, tenant_slug)
        try:
            repo, user, realm = self._check_password(tenant, identifier, password, platform)
        except TenantSuspendedError:
            raise AuthFailure() from None
        role = self.role_of(tenant, user, realm, platform)
        if role is None:
            self._audit(tenant, user.id, "auth.login_failed", user.id, {"realm": realm.name, "reason": "no_role"})
            raise AuthFailure()
        try:
            if user.must_change_password:
                if not new_password:
                    return {"step": "password_change_required"}
                if new_password == password:
                    raise PolicyViolation("weak_password", "the new password must differ from the one-time password")
                self.set_password(tenant, user, new_password, user.id)
                user = repo.local_users.get(user.id)
            if role == Role.admin or user.mfa.totp_enrolled:
                step = "mfa_required" if user.mfa.totp_enrolled else "mfa_enrol"
                return {"step": step, "mfa_token": self._pending_token(tenant, user, realm.name, platform)}
            return self._complete(tenant, user, realm, platform)
        except TenantSuspendedError:
            raise AuthFailure() from None

    # -- tokens --------------------------------------------------------------------------------------------------
    def _pending_token(self, tenant: Any, user: Any, realm_name: str, platform: bool) -> str:
        return self.s.signer.sign(access_claims(
            issuer=self.s.issuer or "", audience=self._audience(tenant, platform), subject=user.id, realm=realm_name,
            session_id="", username=user.username, email=user.email, now=self.now(),
            ttl_seconds=PENDING_TTL_SECONDS, token_use="mfa_pending"))

    def read_pending(self, mfa_token: object) -> tuple[Any, Any, str, bool]:
        """``(tenant, user, realm_name, platform)`` from a valid MFA step token, else ``AuthFailure``."""
        from .realms import audiences_of, peek_claims

        if not isinstance(mfa_token, str):
            raise AuthFailure()
        try:
            audiences = audiences_of(peek_claims(mfa_token))
            claims = PyJwtVerifier(StaticKeys(self.s.signer.verification_keys)).verify(  # type: ignore[arg-type]
                mfa_token, self.s.issuer or "", audiences[0])
            if claims.get("token_use") != "mfa_pending":
                raise ValueError("wrong token use")
            platform = audiences[0] == PLATFORM_AUDIENCE
            tenant_id = DEFAULT_TENANT_ID if platform else audiences[0].removeprefix("dpe-tenant-")
            if not platform and audiences[0] != tenant_audience(tenant_id):
                raise ValueError("wrong audience")
        except Exception:
            raise AuthFailure() from None
        tenant = self.repo.platform.tenants.get(tenant_id)
        if tenant is None or tenant.status.value != "active":
            raise AuthFailure()
        user = self._tenant_repo(tenant).local_users.get(claims["sub"])
        if user is None or user.status != "active" or self.is_locked(user):
            raise AuthFailure()
        return tenant, user, str(claims.get("realm", NATIVE_REALM_NAME)), platform

    def _complete(self, tenant: Any, user: Any, realm: Any, platform: bool) -> dict[str, Any]:
        repo = self._tenant_repo(tenant, user.id)
        repo.local_users.record_success(user.id)
        refresh = new_refresh_token(tenant.id, platform)
        family = repo.auth_sessions.create_family(user.id, realm.id, hash_token(refresh),
                                                  self.now() + timedelta(seconds=self.s.refresh_ttl))
        repo.audit.append("auth.login_succeeded", "local_user", user.id,
                          {"realm": realm.name, "platform": platform, "session": family.id})
        return self._token_body(tenant, user, realm.name, platform, family.id, refresh)

    def _token_body(self, tenant: Any, user: Any, realm_name: str, platform: bool, session_id: str,
                    refresh: str) -> dict[str, Any]:
        access = self.s.signer.sign(access_claims(
            issuer=self.s.issuer or "", audience=self._audience(tenant, platform), subject=user.id, realm=realm_name,
            session_id=session_id, username=user.username, email=user.email, now=self.now(),
            ttl_seconds=self.s.access_ttl))
        return {"step": "complete", "access_token": access, "token_type": "bearer", "expires_in": self.s.access_ttl,
                "refresh_token": refresh}

    # -- MFA -----------------------------------------------------------------------------------------------------
    def enroll_mfa(self, tenant: Any, user: Any) -> dict[str, Any]:
        if user.mfa.totp_enrolled:
            raise PolicyViolation("mfa_already_enrolled", "MFA is already enrolled")
        secret = mfa_mod.new_totp_secret()
        try:
            ref = mfa_mod.store_totp_secret(self.s.secrets, tenant.id, user.id, secret)
        except Exception:
            raise NotConfigured() from None
        self._tenant_repo(tenant, user.id).local_users.set_mfa(user.id, ref, False, [])
        return {"secret": secret, "otpauth_uri": mfa_mod.provisioning_uri(secret, user.email or user.username),
                "step": "mfa_verify"}

    def _totp_secret(self, tenant: Any, user: Any) -> str:
        if user.mfa.totp_ref is None:
            raise AuthFailure()
        try:
            return self.s.secrets.read(user.mfa.totp_ref, tenant.id).reveal()
        except Exception:
            raise AuthFailure() from None

    def _check_second_factor(self, tenant: Any, user: Any, code: str | None, recovery_code: str | None) -> bool:
        """True when the code or an unused recovery code is right. A recovery code is consumed here."""
        now = self.now().timestamp()
        if code:
            step = mfa_mod.match_totp(self._totp_secret(tenant, user), code, now)
            return step is not None and self.s.replay.consume(user.id, step, now)
        if recovery_code and user.mfa.totp_enrolled and isinstance(recovery_code, str) and recovery_code.strip():
            # one atomic compare-and-remove in the repository, so two requests cannot redeem the same code
            return self._tenant_repo(tenant, user.id).local_users.consume_recovery_code(
                user.id, mfa_mod.hash_recovery_code(recovery_code))
        return False

    def confirm_mfa(self, tenant: Any, user: Any, code: str) -> list[str]:
        """Finish enrolment: the first valid code turns MFA on and returns the recovery codes (shown once)."""
        if user.mfa.totp_enrolled or user.mfa.totp_ref is None:
            raise PolicyViolation("mfa_not_pending", "there is no MFA enrolment to confirm")
        if not self._check_second_factor(tenant, user, code, None):
            self._count_failure(tenant, user, NATIVE_REALM_NAME, "bad_mfa_code")
            raise AuthFailure()
        codes = mfa_mod.new_recovery_codes()
        self._tenant_repo(tenant, user.id).local_users.set_mfa(
            user.id, user.mfa.totp_ref, True, [mfa_mod.hash_recovery_code(c) for c in codes])
        return codes

    def verify_mfa(self, address: str, mfa_token: str, code: str | None, recovery_code: str | None) -> dict[str, Any]:
        self._throttle(address)
        self._need_config()
        tenant, user, realm_name, platform = self.read_pending(mfa_token)
        realm = self.native_realm(tenant, platform)
        if realm is None:
            raise AuthFailure()
        try:
            recovery_codes: list[str] | None = None
            if not user.mfa.totp_enrolled:
                recovery_codes = self.confirm_mfa(tenant, user, code or "")
            elif not self._check_second_factor(tenant, user, code, recovery_code):
                self._count_failure(tenant, user, realm_name, "bad_mfa_code")
                raise AuthFailure()
            body = self._complete(tenant, self._tenant_repo(tenant).local_users.get(user.id), realm, platform)
        except TenantSuspendedError:
            raise AuthFailure() from None
        if recovery_codes is not None:
            body["recovery_codes"] = recovery_codes
        return body

    # -- refresh, logout -----------------------------------------------------------------------------------------
    def refresh(self, address: str, refresh_token: str) -> dict[str, Any]:
        self._throttle(address)
        self._need_config()
        parts = split_refresh_token(refresh_token)
        if parts is None:
            raise AuthFailure()
        platform, tenant_id = parts
        tenant = self.repo.platform.tenants.get(tenant_id)
        if tenant is None or tenant.status.value != "active":
            raise AuthFailure()
        repo = self._tenant_repo(tenant)
        replacement = new_refresh_token(tenant.id, platform)
        try:
            result, session = repo.auth_sessions.rotate(hash_token(refresh_token), hash_token(replacement))
            if result != "ok" or session is None:
                raise AuthFailure()  # "reuse" has already revoked the family and written the audit event
            user = repo.local_users.get(session.user_id)
            realms = self._realms_of(tenant, platform)
            realm = next((r for r in realms if r.id == session.realm_id), None)
            if user is None or user.status != "active" or realm is None or (
                    self.role_of(tenant, user, realm, platform) is None):
                repo.auth_sessions.revoke_family(session.family_id, "no_longer_allowed")
                raise AuthFailure()
        except TenantSuspendedError:
            raise AuthFailure() from None
        return self._token_body(tenant, user, realm.name, platform, session.family_id, replacement)

    def _realms_of(self, tenant: Any, platform: bool) -> list[Any]:
        return self.repo.platform.realms.list_platform() if platform else self._tenant_repo(tenant).realms.list()

    def logout(self, refresh_token: str) -> None:
        parts = split_refresh_token(refresh_token)
        if parts is None:
            return
        tenant = self.repo.platform.tenants.get(parts[1])
        if tenant is None:
            return
        repo = self._tenant_repo(tenant)
        session = repo.auth_sessions.get_by_hash(hash_token(refresh_token))
        if session is not None:
            try:
                repo.auth_sessions.revoke_family(session.family_id, "logout")
            except TenantSuspendedError:
                pass

    # -- password change by the signed-in user -------------------------------------------------------------------
    def change_password(self, tenant: Any, user: Any, current: str, new_password: str) -> None:
        if self.is_locked(user) or not passwords.verify_password(user.password_hash, current):
            if not self.is_locked(user):
                self._count_failure(tenant, user, NATIVE_REALM_NAME, "bad_password")
            else:
                passwords.verify_dummy(current)
            raise AuthFailure()
        self.set_password(tenant, user, new_password, user.id, action="auth.password_changed")

    # -- discovery -----------------------------------------------------------------------------------------------
    def discover(self, email: str | None, slug: str | None) -> dict[str, Any]:
        """The same shape for known and unknown input. An unknown input looks like a tenant with local login only."""
        fallback = {"native_login": "enabled", "realms": [{"name": NATIVE_REALM_NAME, "type": "native"}]}
        tenant = self.find_tenant(email, slug)
        if tenant is None:
            return fallback
        mode = native_login_mode(tenant.settings)
        realms = self._tenant_repo(tenant).realms.list()
        listed = [{"name": r.name, "type": r.type} for r in realms
                  if r.enabled and r.type == "oidc" and r.config.get("internal") is not True]
        native = next((r for r in realms if r.type == "native" and r.enabled), None)
        if native is not None and mode != "disabled":
            listed.insert(0, {"name": native.name, "type": "native"})
        return {"native_login": mode, "realms": listed}


def write_one_time_password_file(directory: str, username: str, password: str) -> str:
    """Write ``password`` to a new file (mode 0600, in a 0700 directory) owned by the current user and return the
    path. The file is created exclusively, so an existing file or a planted symlink is never overwritten."""
    import os
    import secrets as _secrets
    import time

    os.makedirs(directory, mode=0o700, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in username)[:64] or "user"
    path = os.path.join(directory, f"{safe}-{time.strftime('%Y%m%dT%H%M%S')}-{_secrets.token_hex(3)}.password")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(password + "\n")
    return path


__all__ = ["AuthFailure", "LoginService", "NotConfigured", "PolicyViolation", "RateLimited"]
