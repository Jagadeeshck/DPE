"""The realm-chain authenticator and the helpers the login service shares with it.

A bearer token is routed by the unverified ``(iss, aud)`` pair to the realm that owns that binding. The tenant is the
realm's tenant, never a request field. Only that tenant's chain runs, in order, and only realms that recognise the
credential take part. A realm that recognises the credential and finds it invalid raises ``FailClosedError``, so no
later authenticator is tried. A credential no realm recognises raises a plain ``AuthenticationError``.
"""
from __future__ import annotations

import base64
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from dpe.tenancy import ActorType, Role, TenantContext
from dpe_api.authn import (
    AuthenticationError,
    FailClosedError,
    JwtVerifier,
    MfaRequiredError,
    PyJwtVerifier,
    _is_id_token,
    bearer_token,
)
from dpe_store.protocol import ConflictError, StoreError

from .jwks import StaticKeys, clean_keys, discover_jwks_uri, fetch_jwks
from .role_mapping import evaluate_rules, legacy_group_rules, resolve_roles
from .services import RealmServices
from .tokens import tenant_audience

INTERNAL_REALM_NAME = "dpe-native"
NATIVE_REALM_NAME = "local"
DEFAULT_MAX_LIFETIME_SECONDS = 3600
MAX_AUDIENCES = 8


def system_ctx(tenant: Any, actor_id: str = "auth-realm") -> TenantContext:
    """A context for the authentication code itself (the realm chain runs before any caller identity exists).
    ``actor_id`` is the user the audit event is about, or ``auth-realm``."""
    return TenantContext(
        tenant_id=tenant.id, user_id=actor_id, role=Role.viewer, tenant_status=tenant.status,
        actor_type=ActorType.user if actor_id != "auth-realm" else ActorType.system,
    )


def is_internal(realm: Any) -> bool:
    return bool(realm.type == "oidc" and realm.config.get("internal") is True)


def local_realm(repo: Any) -> Any:
    """The native realm that local users sign in through (the first enabled one in chain order, as login uses),
    created when the tenant has none. ``repo`` is tenant-bound."""
    for _ in range(2):
        natives = [r for r in repo.realms.list() if r.type == "native"]
        found = next((r for r in natives if r.enabled), None) or next(iter(natives), None)
        if found is not None:
            return found
        try:
            return repo.realms.create("native", NATIVE_REALM_NAME, {})
        except ConflictError:
            continue  # created concurrently, or the name is taken by a realm of another type
    raise ConflictError("no native realm")


def ensure_tenant_realms(services: RealmServices, tenant: Any) -> None:
    """Make sure the tenant has its internal ``dpe-native`` realm (type oidc, bound to the DPE issuer and the tenant
    audience) and, when it has no realm at all, a native realm. Idempotent. No-op without an issuer."""
    if services.issuer is None:
        return
    repo = services.repo.for_tenant(system_ctx(tenant))
    realms = repo.realms.list()
    config = {"internal": True, "issuer": services.issuer, "audience": tenant_audience(tenant.id)}
    internal = next((r for r in realms if is_internal(r)), None)
    try:
        if internal is None:
            repo.realms.create("oidc", INTERNAL_REALM_NAME, config)
        elif internal.config != config:
            repo.realms.update(internal.id, config=config)
        if not any(r.type == "native" for r in realms) and not any(not is_internal(r) for r in realms):
            repo.realms.create("native", NATIVE_REALM_NAME, {})
    except ConflictError:
        pass  # a concurrent request created it


def _b64json(segment: str) -> Any:
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def peek_claims(token: str) -> dict[str, Any]:
    """The unverified payload. Used only to find the realm; nothing here is trusted until the realm verifies it."""
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthenticationError()
    try:
        claims = _b64json(parts[1])
    except (ValueError, UnicodeDecodeError):
        raise AuthenticationError() from None
    if not isinstance(claims, dict):
        raise AuthenticationError()
    return claims


def _header_kid(token: str) -> str | None:
    try:
        kid = _b64json(token.split(".")[0]).get("kid")
    except Exception:
        return None
    return kid if isinstance(kid, str) else None


def audiences_of(claims: dict[str, Any]) -> list[str]:
    aud = claims.get("aud")
    values = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
    return [a for a in values if isinstance(a, str) and a][:MAX_AUDIENCES]


def realm_recognises(config: dict[str, Any], issuer: str, audiences: list[str]) -> bool:
    cfg_issuer, cfg_aud = config.get("issuer"), config.get("audience")
    return (
        isinstance(cfg_issuer, str)
        and cfg_issuer.lower() == issuer.lower()
        and isinstance(cfg_aud, str)
        and cfg_aud in audiences
    )


def local_facts(realm_name: str, realm_id: str, user: Any) -> dict[str, Any]:
    """Role-mapping facts of a local user signed in through a native realm (also used for DPE-issued tokens)."""
    return {"realm": realm_name, "realm_id": realm_id, "subject": user.id, "username": user.username,
            "email": user.email, "claims": {}}


def external_facts(realm_name: str, realm_id: str, claims: dict[str, Any]) -> dict[str, Any]:
    """Facts of an identity verified by an oidc or jwt realm. ``email`` is set only when the IdP marks it verified
    (``email_verified`` true), so an address a user typed in at the IdP cannot satisfy an email rule."""
    verified_email = claims.get("email_verified") in (True, "true")
    return {
        "realm": realm_name,
        "realm_id": realm_id,
        "subject": str(claims["sub"]),
        "username": str(claims.get("preferred_username") or claims["sub"]),
        "email": str(claims.get("email") or "") if verified_email else "",
        "claims": claims,
    }


@dataclass
class _Handler:
    tenant_id: str
    realm_id: str | None
    name: str
    type: str
    config: dict[str, Any]
    mappings: list[Any] | None = None  # legacy virtual realm: mappings synthesised from tenant settings
    internal: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class RealmChainAuthenticator:
    def __init__(
        self,
        repo: Any,
        services: RealmServices | Callable[[], RealmServices],
        verifier: JwtVerifier | None = None,
    ) -> None:
        self._repo = repo
        self._services = services
        self._verifier = verifier  # injected for tests and legacy setups; external realms only

    @property
    def services(self) -> RealmServices:
        return self._services() if callable(self._services) else self._services

    # -- locating the realm --------------------------------------------------------------------------------------
    def _locate(self, issuer: str, audiences: list[str]) -> _Handler | None:
        platform = self._repo.platform
        found = [r for aud in audiences if (r := platform.realms.find_by_binding(issuer, aud)) is not None]
        tenant_ids = {r.tenant_id for r in found if r.tenant_id is not None}
        if len(tenant_ids) > 1:
            raise FailClosedError()  # one token must never be claimed by two tenants
        if tenant_ids:
            tenant_id = next(iter(tenant_ids))
            for realm in platform.realms.list_for_tenant(tenant_id):
                handles = realm.enabled and realm.type in ("oidc", "jwt")
                if handles and realm_recognises(realm.config, issuer, audiences):
                    return _Handler(tenant_id, realm.id, realm.name, realm.type, dict(realm.config),
                                    internal=is_internal(realm))
            return None
        return self._legacy(issuer, audiences)

    def _legacy(self, issuer: str, audiences: list[str]) -> _Handler | None:
        """A virtual oidc realm from the tenant settings ``oidc_issuer``/``oidc_audience``/``idp_groups_claim``/
        ``idp_group_roles``, used only when no stored realm of that tenant covers the issuer. When the settings of
        two tenants name the same (issuer, audience) pair the token is refused: it must never reach either tenant."""
        claimed = [
            t for t in self._repo.platform.tenants.list()
            if (t.settings or {}).get("oidc_issuer") == issuer and (t.settings or {}).get("oidc_audience") in audiences
        ]
        if len(claimed) > 1:
            raise FailClosedError()
        for tenant in claimed:
            settings = tenant.settings or {}
            stored = self._repo.platform.realms.list_for_tenant(tenant.id)
            if any(r.type in ("oidc", "jwt") and str(r.config.get("issuer", "")).lower() == issuer.lower()
                   for r in stored):
                return None
            config = {"issuer": issuer, "audience": settings["oidc_audience"],
                      "groups_claim": settings.get("idp_groups_claim") or "groups"}
            return _Handler(tenant.id, None, "oidc-legacy", "oidc", config, mappings=legacy_group_rules(settings))
        return None

    # -- verification --------------------------------------------------------------------------------------------
    def _keys_source(self, handler: _Handler, kid: str | None = None) -> Callable[[], list[dict[str, Any]]]:
        services = self.services
        config = handler.config
        if handler.internal:
            return services.signer.verification_keys
        pinned = config.get("keys")
        if handler.type == "jwt" and isinstance(pinned, list) and pinned:
            return lambda: clean_keys({"keys": pinned})

        def fetch() -> list[dict[str, Any]]:
            url = config.get("jwks_url") or config.get("jwks_uri")
            return fetch_jwks(services.fetcher, url or discover_jwks_uri(services.fetcher, config["issuer"]))

        cache_key = handler.realm_id or f"legacy:{handler.tenant_id}:{config['issuer']}"
        return lambda: services.key_cache.get(cache_key, fetch, kid)

    def _verify(self, handler: _Handler, token: str) -> dict[str, Any]:
        config = handler.config
        verifier: JwtVerifier = (
            self._verifier if self._verifier is not None and not handler.internal
            else PyJwtVerifier(StaticKeys(self._keys_source(handler, _header_kid(token))))  # type: ignore[arg-type]
        )
        claims = verifier.verify(token, config["issuer"], config["audience"])
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or _is_id_token(claims):
            raise ValueError("not an access token")
        if handler.type == "jwt":
            self._check_jwt(config, claims)
        return claims

    @staticmethod
    def _check_jwt(config: dict[str, Any], claims: dict[str, Any]) -> None:
        pattern = config.get("sub_pattern")
        if not isinstance(pattern, str) or not pattern:
            raise ValueError("jwt realm has no sub pattern")
        if not evaluate_rules({"field": {"name": "claims.sub", "glob": pattern}}, {"claims": claims}):
            raise ValueError("subject does not match")
        limit = config.get("max_lifetime_seconds", DEFAULT_MAX_LIFETIME_SECONDS)
        lifetime = claims["exp"] - claims["iat"]
        if not isinstance(limit, int) or isinstance(lifetime, bool) or not isinstance(lifetime, (int, float)):
            raise ValueError("lifetime")
        if lifetime > limit:
            raise ValueError("token lifetime is too long")

    def _internal_facts(self, tenant: Any, claims: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        """Facts for a DPE-issued token, and the live session: the session, user, realm and policy must still allow
        it (see ``sessions.load_live_session``)."""
        from .sessions import SessionInvalid, load_live_session

        if claims.get("token_use") != "access":
            raise ValueError("not an access token")
        try:
            live = load_live_session(self.services, tenant, str(claims.get("sid", "")), str(claims["sub"]))
        except SessionInvalid:
            raise ValueError("session is not active") from None
        facts = local_facts(str(claims.get("realm", "")), live.realm.id, live.user)
        return {**facts, "claims": claims}, live

    # -- entry point ---------------------------------------------------------------------------------------------
    def authenticate(self, authorization: str | None) -> TenantContext:
        token = bearer_token(authorization)
        claims = peek_claims(token)
        issuer = claims.get("iss")
        audiences = audiences_of(claims)
        if not isinstance(issuer, str) or not issuer or not audiences:
            raise AuthenticationError()
        handler = self._locate(issuer, audiences)
        if handler is None:
            raise AuthenticationError()
        tenant = self._repo.platform.tenants.get(handler.tenant_id)
        if tenant is None:
            raise FailClosedError()
        try:
            verified = self._verify(handler, token)
            live = None
            if handler.internal:
                facts, live = self._internal_facts(tenant, verified)
            else:
                facts = external_facts(handler.name, handler.realm_id or "", verified)
            mappings = (
                handler.mappings
                if handler.mappings is not None
                else self._repo.for_tenant(system_ctx(tenant)).role_mappings.list()
            )
        except StoreError:
            raise
        except Exception:
            raise FailClosedError() from None
        role = resolve_roles(mappings, facts)
        if role is None:
            raise FailClosedError()
        ctx = TenantContext(tenant_id=tenant.id, user_id=str(verified["sub"]), role=role, tenant_status=tenant.status)
        if live is not None and not live.mfa_verified:
            from .sessions import role_requires_mfa

            if role_requires_mfa(tenant, role):
                raise MfaRequiredError(ctx)
        return ctx
