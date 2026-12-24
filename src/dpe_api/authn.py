"""Authenticators that turn a credential into a ``TenantContext`` (docs/contracts/tenancy.md).

Every failure raises ``AuthenticationError`` with no detail, so callers cannot tell which check failed.
Tenant status is always read live from the repository.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from dpe.tenancy import DEFAULT_TENANT_ID, Role, TenantContext

ROLE_RANK = {Role.viewer: 0, Role.builder: 1, Role.approver: 2, Role.admin: 3}


class AuthenticationError(Exception):
    """Credential missing, malformed, unknown or expired. Carries no detail by design."""


class FailClosedError(AuthenticationError):
    """A realm recognised the credential and found it invalid. The chain stops here and must not try another
    authenticator. Carries no detail, like its parent."""


class MfaRequiredError(FailClosedError):
    """The identity is valid but its role needs a second factor the session has not passed. ``context`` is the
    identity (so the MFA step routes know who is stepping up); the routes answer 401 ``mfa_required``."""

    def __init__(self, context: TenantContext | None = None) -> None:
        super().__init__()
        self.context = context


class LegacyConfigError(Exception):
    """The legacy DPE_API_USERS setting is not valid."""


class Authenticator(Protocol):
    def authenticate(self, authorization: str | None) -> TenantContext: ...


class JwtVerifier(Protocol):
    def verify(self, token: str, issuer: str, audience: str | None) -> dict[str, Any]:
        """Return verified claims. Raise any exception for a bad signature, expiry or audience."""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise AuthenticationError()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError()
    return token.strip()


def _context(repo: Any, tenant_id: str, user_id: str, role: Role) -> TenantContext:
    if repo is None:
        return TenantContext(tenant_id=tenant_id, user_id=user_id, role=role)
    tenant = repo.platform.tenants.get(tenant_id)
    if tenant is None:
        raise AuthenticationError()
    return TenantContext(tenant_id=tenant.id, user_id=user_id, role=role, tenant_status=tenant.status)


class TokenAuthenticator:
    """Static API tokens. Only sha256 hashes are stored; comparison is constant time."""

    def __init__(self, repo: Any) -> None:
        self._repo = repo
        self._entries: list[tuple[str, str, str, Role]] = []
        self._lock = threading.Lock()

    def add_hashed_token(self, token_hash: str, tenant_id: str, user_id: str, role: Role) -> None:
        with self._lock:
            self._entries.append((token_hash, tenant_id, user_id, role))

    def authenticate(self, authorization: str | None) -> TenantContext:
        candidate = hash_token(bearer_token(authorization))
        match: tuple[str, str, str, Role] | None = None
        with self._lock:
            for entry in self._entries:
                if hmac.compare_digest(entry[0], candidate):
                    match = entry
        if match is None:
            raise AuthenticationError()
        return _context(self._repo, match[1], match[2], match[3])


class LegacyEnvAuthenticator:
    """DPE_API_TOKEN, DPE_API_USERS and DPE_API_ALLOW_UNAUTHENTICATED_DEV map to the default tenant."""

    def __init__(self, repo: Any = None, tenant_id: str = DEFAULT_TENANT_ID) -> None:
        self._repo = repo
        self._tenant_id = tenant_id

    def _users(self) -> list[tuple[str, str, Role]]:
        users: list[tuple[str, str, Role]] = []
        single = os.getenv("DPE_API_TOKEN")
        if single:
            users.append((hash_token(single), "local-admin", Role.admin))
        raw = os.getenv("DPE_API_USERS")
        if raw:
            try:
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("not an object")
                for token, data in parsed.items():
                    users.append((hash_token(token), str(data["username"]), Role(data["role"])))
            except (ValueError, KeyError, TypeError) as exc:
                raise LegacyConfigError("Invalid DPE_API_USERS configuration") from exc
        return users

    def authenticate(self, authorization: str | None) -> TenantContext:
        if not authorization:
            if os.getenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", "false").lower() == "true":
                return _context(self._repo, self._tenant_id, "dev-user", Role.admin)
            raise AuthenticationError()
        candidate = hash_token(bearer_token(authorization))
        match: tuple[str, str, Role] | None = None
        for entry in self._users():
            if hmac.compare_digest(entry[0], candidate):
                match = entry
        if match is None:
            raise AuthenticationError()
        return _context(self._repo, self._tenant_id, match[1], match[2])


class JwksCache:
    """Caches the key set per issuer for ``ttl`` seconds. ``fetch(issuer)`` loads it."""

    def __init__(self, fetch: Callable[[str], Any], ttl: float = 300.0, clock: Callable[[], float] = time.monotonic):
        self._fetch = fetch
        self._ttl = ttl
        self._clock = clock
        self._items: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, issuer: str) -> Any:
        with self._lock:
            hit = self._items.get(issuer)
            if hit is not None and self._clock() - hit[0] < self._ttl:
                return hit[1]
        keys = self._fetch(issuer)
        with self._lock:
            self._items[issuer] = (self._clock(), keys)
        return keys


class PyJwtVerifier:
    """RS256 verifier on PyJWT. PyJWT is imported lazily, so it is needed only when OIDC is used."""

    def __init__(self, jwks: JwksCache) -> None:
        self._jwks = jwks

    def verify(self, token: str, issuer: str, audience: str | None) -> dict[str, Any]:
        try:
            import jwt  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise RuntimeError("PyJWT is required for OIDC authentication") from exc
        kid = jwt.get_unverified_header(token).get("kid")
        keys = self._jwks.get(issuer)
        key = next((k for k in keys if k.get("kid") == kid), None)
        if key is None:
            raise ValueError("unknown signing key")
        public_key = jwt.PyJWK(key).key
        if not audience:
            raise ValueError("audience is required")
        options = {"require": ["exp", "iat", "sub"], "verify_aud": True}
        return jwt.decode(token, public_key, algorithms=["RS256"], issuer=issuer, audience=audience, options=options)


def unverified_issuer(token: str) -> str:
    """Read ``iss`` to locate the tenant. The value is trusted only after the verifier accepts the token."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        issuer = claims["iss"]
    except (IndexError, ValueError, KeyError, TypeError) as exc:
        raise AuthenticationError() from exc
    if not isinstance(issuer, str) or not issuer:
        raise AuthenticationError()
    return issuer


def _is_id_token(claims: dict[str, Any]) -> bool:
    """ID tokens are not bearers. They carry a ``nonce`` or are marked ``id``/``id_token`` by ``token_use``/``typ``."""
    if "nonce" in claims:
        return True
    marks = (str(claims.get("token_use", "")).lower(), str(claims.get("typ", "")).lower())
    return any(m in ("id", "id_token") for m in marks)


class OidcAuthenticator:
    """Tenant settings: ``oidc_issuer``, optional ``oidc_audience``, ``idp_groups_claim`` and ``idp_group_roles``."""

    def __init__(self, repo: Any, verifier: JwtVerifier) -> None:
        self._repo = repo
        self._verifier = verifier

    def authenticate(self, authorization: str | None) -> TenantContext:
        token = bearer_token(authorization)
        issuer = unverified_issuer(token)
        tenant = next((t for t in self._repo.platform.tenants.list() if t.settings.get("oidc_issuer") == issuer), None)
        if tenant is None or not tenant.settings.get("oidc_audience"):
            raise AuthenticationError()
        try:
            claims = self._verifier.verify(token, issuer, tenant.settings.get("oidc_audience"))
        except Exception as exc:
            raise AuthenticationError() from exc
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise AuthenticationError()
        if _is_id_token(claims):
            raise AuthenticationError()
        role = self._role_from_groups(tenant.settings, claims)
        if role is None:
            raise AuthenticationError()
        return TenantContext(tenant_id=tenant.id, user_id=subject, role=role, tenant_status=tenant.status)

    @staticmethod
    def _role_from_groups(settings: dict[str, Any], claims: dict[str, Any]) -> Role | None:
        mapping = settings.get("idp_group_roles") or {}
        groups = claims.get(settings.get("idp_groups_claim", "groups")) or []
        if isinstance(groups, str):
            groups = [groups]
        roles: list[Role] = []
        for group in groups:
            try:
                if group in mapping:
                    roles.append(Role(mapping[group]))
            except (ValueError, TypeError):
                continue
        return max(roles, key=ROLE_RANK.__getitem__) if roles else None


class ChainAuthenticator:
    """Tries each authenticator in order. The first success wins; if all fail, the failure is identical."""

    def __init__(self, authenticators: list[Authenticator]) -> None:
        self._authenticators = authenticators

    def authenticate(self, authorization: str | None) -> TenantContext:
        for authenticator in self._authenticators:
            try:
                return authenticator.authenticate(authorization)
            except FailClosedError:
                raise
            except AuthenticationError:
                continue
        raise AuthenticationError()


__all__ = [
    "AuthenticationError",
    "Authenticator",
    "ChainAuthenticator",
    "FailClosedError",
    "JwksCache",
    "JwtVerifier",
    "LegacyConfigError",
    "LegacyEnvAuthenticator",
    "MfaRequiredError",
    "OidcAuthenticator",
    "PyJwtVerifier",
    "TokenAuthenticator",
    "hash_token",
]
