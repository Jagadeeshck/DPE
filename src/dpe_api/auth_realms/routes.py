"""``/v1/auth``: realms, role mappings, local users, native login, MFA, refresh, discovery, JWKS and platform routes.

Admin routes follow the multitenancy rules: the tenant comes from the credential (``tenant_ctx``), a body or query
``tenant_id`` that differs is a 403, another tenant's id is a 404, a suspended tenant cannot write. The unauthenticated
routes (login, refresh, logout, MFA steps, discover, JWKS) never read a tenant id from the request.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from dpe.telemetry import scrub_text
from dpe.tenancy import DEFAULT_TENANT_ID, TenantContext
from dpe_api.authn import AuthenticationError, Authenticator, MfaRequiredError, PyJwtVerifier, bearer_token
from dpe_api.dependencies import get_authenticator, get_realm_services, get_repository
from dpe_api.guards import (
    SAFE_METHODS,
    Permission,
    check_body_tenant,
    check_secret_ref,
    mfa_required,
    not_found,
    require,
    unauthorized,
)
from dpe_api.governance.servicenow.hosts import address_blocked
from dpe_store.memory import TenantSuspendedError
from dpe_store.models import SecretRef
from dpe_store.protocol import ConflictError, StoreError

from . import passwords
from .jwks import StaticKeys, clean_keys, discover_jwks_uri, fetch_jwks, has_private_material
from .login import ONE_TIME_PASSWORD_TTL, AuthFailure, LoginService, NotConfigured, PolicyViolation, RateLimited
from .realms import is_internal, local_facts, local_realm, peek_claims, system_ctx
from .role_mapping import evaluate_rules, local_user_rules, requires_realm, resolve_roles
from .services import RealmServices
from .sessions import load_live_session, revoke_tenant_native_sessions, revoke_user_sessions
from .ssrf import SsrfError, check_url
from .tokens import PLATFORM_AUDIENCE, SigningUnavailable

router = APIRouter(prefix="/v1/auth", tags=["auth"])

MANUAL_LOCK = timedelta(days=36500)  # "until an administrator unlocks it"
CONFLICT_BODY = {"code": "conflict", "message": "The name or binding is already in use"}
MAX_RULES_BYTES = 16_000
ALLOWED_CONFIG: dict[str, frozenset[str]] = {
    "native": frozenset({"break_glass_users", "operators"}),
    "oidc": frozenset({"issuer", "audience", "client_id", "client_secret", "groups_claim", "jwks_url", "jwks_uri"}),
    "jwt": frozenset({"issuer", "audience", "jwks_url", "keys", "sub_pattern", "max_lifetime_seconds"}),
}


def _address(request: Request, services: RealmServices) -> str:
    """The client address for the rate limiter: the socket peer, or the X-Forwarded-For client when the peer is one
    of ``DPE_TRUSTED_PROXIES``."""
    return services.client_address(request.client.host if request.client else None,
                                   request.headers.get("x-forwarded-for"))


def _unprocessable(message: object, code: str = "invalid_request") -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                         detail={"code": code, "message": scrub_text(message)})


def _conflict() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_BODY)


def _translate(exc: Exception) -> HTTPException:
    """The one place where login-flow errors become HTTP. Every credential failure is the same 401."""
    if isinstance(exc, RateLimited):
        return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                             detail={"code": "rate_limited", "message": "Too many attempts"},
                             headers={"Retry-After": str(exc.retry_after)})
    if isinstance(exc, (NotConfigured, SigningUnavailable)):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                             detail={"code": "auth_not_configured", "message": "Authentication is not configured"})
    if isinstance(exc, PolicyViolation):
        status_code = 409 if exc.code.startswith("mfa_") else status.HTTP_422_UNPROCESSABLE_CONTENT
        return HTTPException(status_code=status_code, detail={"code": exc.code, "message": scrub_text(exc.message)})
    return unauthorized()


def _flow(call: Any) -> Any:
    try:
        return call()
    except MfaRequiredError:
        raise mfa_required() from None
    except (AuthFailure, RateLimited, NotConfigured, SigningUnavailable, PolicyViolation) as exc:
        raise _translate(exc) from None
    except TenantSuspendedError:
        raise unauthorized() from None


def _service(services: RealmServices = Depends(get_realm_services)) -> LoginService:
    return LoginService(services)


# -- request models ---------------------------------------------------------------------------------------------


class LoginBody(BaseModel):
    """The tenant is found from the email domain or the slug. Any ``tenant_id`` field is ignored."""

    model_config = ConfigDict(extra="ignore")
    username: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=512)
    tenant: str | None = Field(default=None, max_length=128)
    new_password: str | None = Field(default=None, max_length=512)


class RefreshBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    refresh_token: str = Field(min_length=1, max_length=4096)  # longer than any real one: split_refresh_token says no


class MfaBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    mfa_token: str | None = Field(default=None, max_length=4096)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=64)
    tenant_id: str | None = Field(default=None, max_length=128)  # never decides scope; a mismatch is 403


class PasswordChangeBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    current_password: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=1, max_length=512)


class RealmIn(BaseModel):
    type: Literal["native", "oidc", "jwt"]
    name: str = Field(min_length=1, max_length=128)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    order: int | None = Field(default=None, ge=0)
    tenant_id: str | None = None


class RealmUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    config: dict[str, Any] | None = None
    enabled: bool | None = None
    order: int | None = Field(default=None, ge=0)
    tenant_id: str | None = None


class OrderBody(BaseModel):
    ids: list[str] = Field(max_length=200)
    tenant_id: str | None = None


class RealmTestBody(BaseModel):
    token: str | None = Field(default=None, max_length=8192)
    tenant_id: str | None = None


class MappingIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    roles: list[Literal["viewer", "builder", "approver", "admin"]] = Field(min_length=1)
    rules: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    tenant_id: str | None = None


class MappingUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    roles: list[Literal["viewer", "builder", "approver", "admin"]] | None = Field(default=None, min_length=1)
    rules: dict[str, Any] | None = None
    enabled: bool | None = None
    tenant_id: str | None = None


class PreviewBody(BaseModel):
    realm: str = ""
    realm_id: str = ""
    subject: str = ""
    username: str = ""
    email: str = ""
    claims: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str | None = None


class UserIn(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    email: str = Field(default="", max_length=320)
    password: str | None = Field(default=None, max_length=512)
    role: Literal["viewer", "builder", "approver", "admin"] | None = None
    tenant_id: str | None = None


class UserUpdate(BaseModel):
    status: Literal["active", "disabled"] | None = None
    role: Literal["viewer", "builder", "approver", "admin"] | None = None
    reset_password: bool = False
    tenant_id: str | None = None


# -- config validation ------------------------------------------------------------------------------------------


def _check_rules(rules: Any) -> dict[str, Any]:
    import json

    if not isinstance(rules, dict) or len(json.dumps(rules, default=str)) > MAX_RULES_BYTES:
        raise _unprocessable("rules must be an object of at most 16 KB")
    if requires_realm(rules):
        raise _unprocessable("a rule on subject, username or email needs a top-level all with a realm or realm_id "
                             "condition", "mapping_requires_realm")
    return rules


def _blocked_literal(host: str) -> bool:
    """True for an IP literal that is not globally routable. Names are resolved and checked at fetch time."""
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address_blocked(host.strip("[]"))


def validate_config(realm_type: str, config: dict[str, Any], services: RealmServices,
                    ctx: TenantContext | None) -> None:
    """422 on a bad config, 409 when it would bind the DPE issuer. Raw secrets are refused by the store as well."""
    if "internal" in config:
        raise _unprocessable("config.internal cannot be set")
    unknown = sorted(set(config) - ALLOWED_CONFIG[realm_type])
    if unknown:
        raise _unprocessable(f"unknown config keys: {', '.join(unknown)}")
    if realm_type == "native":
        for key in ("break_glass_users", "operators"):
            names = config.get(key, [])
            if not isinstance(names, list) or len(names) > 50 or not all(isinstance(n, str) and n for n in names):
                raise _unprocessable(f"{key} must be a list of at most 50 user names")
        return
    for key in ("issuer", "audience"):
        if not isinstance(config.get(key), str) or not config[key] or len(config[key]) > 2048:
            raise _unprocessable(f"{key} is required")
    for key in ("issuer", "jwks_url", "jwks_uri"):
        if key in config:
            try:
                host, _, _ = check_url(config[key])
                if _blocked_literal(host):
                    raise SsrfError("address is not allowed")
            except SsrfError:
                raise _unprocessable(f"{key} must be an https URL on a public host") from None
    if services.issuer and config["issuer"].rstrip("/").lower() == services.issuer.rstrip("/").lower():
        raise _conflict()  # the DPE issuer is reserved for DPE-signed tokens
    for tenant in services.repo.platform.tenants.list():
        legacy = tenant.settings or {}
        same_issuer = str(legacy.get("oidc_issuer") or "").lower() == config["issuer"].lower()
        if (ctx is None or tenant.id != ctx.tenant_id) and same_issuer \
                and legacy.get("oidc_audience") == config["audience"]:
            raise _conflict()  # another tenant's settings already own this (issuer, audience) pair
    if realm_type == "jwt":
        if not isinstance(config.get("sub_pattern"), str) or not config["sub_pattern"]:
            raise _unprocessable("sub_pattern is required")
        if ("keys" in config) == ("jwks_url" in config):
            raise _unprocessable("give exactly one of jwks_url and keys")
        keys = config.get("keys", [])
        if not isinstance(keys, list) or len(keys) > 20 or any(has_private_material(k) for k in keys):
            raise _unprocessable("keys must be a list of public JWKs")
        limit = config.get("max_lifetime_seconds", 3600)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 86400:
            raise _unprocessable("max_lifetime_seconds must be between 1 and 86400")
    for value in config.values():
        if ctx is not None and isinstance(value, dict) and {"backend", "name", "scope"} <= value.keys():
            try:
                check_secret_ref(ctx, SecretRef(**value))
            except ValueError:
                raise _unprocessable("invalid secret reference") from None


def _realm_body(realm: Any) -> dict[str, Any]:
    return {"id": realm.id, "name": realm.name, "type": realm.type, "order": realm.order, "enabled": realm.enabled,
            "config": realm.config, "internal": is_internal(realm), "created_at": realm.created_at,
            "updated_at": realm.updated_at}


def _mapping_body(mapping: Any) -> dict[str, Any]:
    return {"id": mapping.id, "name": mapping.name, "enabled": mapping.enabled, "roles": list(mapping.roles),
            "rules": mapping.rules, "created_at": mapping.created_at, "updated_at": mapping.updated_at}


def _guard(call: Any) -> Any:
    """Store errors of the admin routes: a uniqueness clash is the generic 409, a bad value is a 422."""
    try:
        return call()
    except ConflictError:
        raise _conflict() from None
    except (ValueError, StoreError) as exc:
        if isinstance(exc, TenantSuspendedError):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_suspended") from None
        raise _unprocessable(exc) from None


# -- realms -----------------------------------------------------------------------------------------------------


@router.get("/realms")
def list_realms(ctx: TenantContext = Depends(require(Permission.admin)), repo: Any = Depends(get_repository)):
    return {"items": [_realm_body(r) for r in repo.for_tenant(ctx).realms.list()]}


@router.post("/realms", status_code=status.HTTP_201_CREATED)
def create_realm(payload: RealmIn, ctx: TenantContext = Depends(require(Permission.admin)),
                 repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    validate_config(payload.type, payload.config, services, ctx)
    return _realm_body(_guard(lambda: repo.for_tenant(ctx).realms.create(
        payload.type, payload.name, payload.config, payload.enabled, payload.order)))


@router.put("/realms/order")
def reorder_realms(payload: OrderBody, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo: Any = Depends(get_repository)):
    check_body_tenant(ctx, payload.tenant_id)
    trepo = repo.for_tenant(ctx)
    if not _guard(lambda: trepo.realms.reorder(payload.ids)):
        raise not_found()
    return {"items": [_realm_body(r) for r in trepo.realms.list()]}


def _own_realm(trepo: Any, realm_id: str) -> Any:
    realm = trepo.realms.get(realm_id)
    if realm is None:
        raise not_found()
    return realm


@router.put("/realms/{realm_id}")
def update_realm(realm_id: str, payload: RealmUpdate, ctx: TenantContext = Depends(require(Permission.admin)),
                 repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    trepo = repo.for_tenant(ctx)
    realm = _own_realm(trepo, realm_id)
    if is_internal(realm):
        raise _conflict()
    fields = payload.model_dump(exclude_none=True, exclude={"tenant_id"})
    if "config" in fields:
        validate_config(realm.type, fields["config"], services, ctx)
    updated = _guard(lambda: trepo.realms.update(realm_id, **fields))
    if updated is None:
        raise not_found()
    if realm.type == "native" and (fields.get("enabled") is False or "config" in fields):
        _end_native_sessions(services, repo, ctx, "realm_changed")
    return _realm_body(updated)


def _end_native_sessions(services: RealmServices, repo: Any, ctx: TenantContext, reason: str) -> None:
    """A native realm was disabled, deleted or reconfigured (its break-glass list changed): every local session of the
    tenant ends. Users sign in again under the new policy."""
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    if tenant is not None:
        _guard(lambda: revoke_tenant_native_sessions(services, tenant, reason))


@router.delete("/realms/{realm_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_realm(realm_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                 repo: Any = Depends(get_repository),
                 services: RealmServices = Depends(get_realm_services)) -> Response:
    trepo = repo.for_tenant(ctx)
    realm = _own_realm(trepo, realm_id)
    if is_internal(realm):
        raise _conflict()
    if not _guard(lambda: trepo.realms.delete(realm_id)):
        raise not_found()
    if realm.type == "native":
        _end_native_sessions(services, repo, ctx, "realm_deleted")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def run_realm_test(services: RealmServices, realm: Any, token: str | None) -> dict[str, Any]:
    """Fetch discovery and the key set (SSRF-safe) and, when given, verify a sample token. Fixed vocabulary only:
    no URL, key, claim or exception text is returned."""
    checks: list[dict[str, Any]] = []
    config = realm.config
    keys: list[dict[str, Any]] | None = None
    if realm.type == "native" or is_internal(realm):
        return {"ok": True, "checks": [{"name": realm.type, "ok": True}]}
    try:
        if realm.type == "jwt" and config.get("keys"):
            keys = clean_keys({"keys": config["keys"]})
            checks.append({"name": "pinned_keys", "ok": bool(keys), "keys": len(keys)})
        else:
            uri = config.get("jwks_url") or config.get("jwks_uri")
            if not uri:
                uri = discover_jwks_uri(services.fetcher, config["issuer"])
                checks.append({"name": "discovery", "ok": True})
            keys = fetch_jwks(services.fetcher, uri)
            checks.append({"name": "jwks", "ok": bool(keys), "keys": len(keys)})
    except Exception:
        checks.append({"name": "discovery" if not checks else "jwks", "ok": False})
    if token and keys is not None:
        try:
            PyJwtVerifier(StaticKeys(lambda: keys)).verify(token, config["issuer"], config["audience"])  # type: ignore
            checks.append({"name": "sample_token", "ok": True})
        except Exception:
            checks.append({"name": "sample_token", "ok": False})
    return {"ok": all(c["ok"] for c in checks) and bool(checks), "checks": checks}


@router.post("/realms/{realm_id}/test")
def test_realm(realm_id: str, payload: RealmTestBody | None = None,
               ctx: TenantContext = Depends(require(Permission.admin)), repo: Any = Depends(get_repository),
               services: RealmServices = Depends(get_realm_services)):
    body = payload or RealmTestBody()
    check_body_tenant(ctx, body.tenant_id)
    realm = _own_realm(repo.for_tenant(ctx), realm_id)
    return run_realm_test(services, realm, body.token)


# -- role mappings ----------------------------------------------------------------------------------------------


@router.get("/role-mappings")
def list_mappings(ctx: TenantContext = Depends(require(Permission.admin)), repo: Any = Depends(get_repository)):
    return {"items": [_mapping_body(m) for m in repo.for_tenant(ctx).role_mappings.list()]}


@router.post("/role-mappings", status_code=status.HTTP_201_CREATED)
def create_mapping(payload: MappingIn, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    _check_rules(payload.rules)
    trepo = repo.for_tenant(ctx)
    before = _local_roles(trepo)
    created = _guard(lambda: trepo.role_mappings.create(payload.name, list(payload.roles), payload.rules,
                                                        payload.enabled))
    _revoke_role_changes(services, trepo, before, ctx.user_id)
    return _mapping_body(created)


@router.post("/role-mappings/preview")
def preview_mappings(payload: PreviewBody, ctx: TenantContext = Depends(require(Permission.admin)),
                     repo: Any = Depends(get_repository)):
    check_body_tenant(ctx, payload.tenant_id)
    facts = {"realm": payload.realm, "realm_id": payload.realm_id, "subject": payload.subject,
             "username": payload.username, "email": payload.email, "claims": payload.claims}
    mappings = repo.for_tenant(ctx).role_mappings.list()
    role = resolve_roles(mappings, facts)
    matched = [m.name for m in mappings if m.enabled and evaluate_rules(m.rules, facts)]
    return {"role": role.value if role is not None else None, "matched": matched}


@router.put("/role-mappings/{mapping_id}")
def update_mapping(mapping_id: str, payload: MappingUpdate, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    fields = payload.model_dump(exclude_none=True, exclude={"tenant_id"})
    if "rules" in fields:
        _check_rules(fields["rules"])
    trepo = repo.for_tenant(ctx)
    before = _local_roles(trepo)
    updated = _guard(lambda: trepo.role_mappings.update(mapping_id, **fields))
    if updated is None:
        raise not_found()
    _revoke_role_changes(services, trepo, before, ctx.user_id)
    return _mapping_body(updated)


@router.delete("/role-mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mapping(mapping_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo: Any = Depends(get_repository),
                   services: RealmServices = Depends(get_realm_services)) -> Response:
    trepo = repo.for_tenant(ctx)
    before = _local_roles(trepo)
    if not _guard(lambda: trepo.role_mappings.delete(mapping_id)):
        raise not_found()
    _revoke_role_changes(services, trepo, before, ctx.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- local users (tenant admin) ---------------------------------------------------------------------------------


def _local_mapping_name(username: str) -> str:
    return f"local:{username.lower()}"


def _set_user_role(trepo: Any, user: Any, role: str | None) -> None:
    """A user's role is a role mapping named ``local:<username>`` bound to the native realm id and the user id."""
    name = _local_mapping_name(user.username)
    existing = next((m for m in trepo.role_mappings.list() if m.name == name), None)
    if role is None:
        if existing is not None:
            trepo.role_mappings.delete(existing.id)
        return
    rules = local_user_rules(local_realm(trepo).id, user.id)
    if existing is None:
        trepo.role_mappings.create(name, [role], rules)
    else:
        trepo.role_mappings.update(existing.id, roles=[role], rules=rules, enabled=True)


def _local_roles(trepo: Any) -> dict[str, str | None]:
    """The role every local user of the tenant resolves to now (user id -> role value or None)."""
    realm = next((r for r in trepo.realms.list() if r.type == "native" and r.enabled), None)
    if realm is None:
        return {}
    mappings = trepo.role_mappings.list()
    roles = {u.id: resolve_roles(mappings, local_facts(realm.name, realm.id, u)) for u in trepo.local_users.list()}
    return {uid: role.value if role is not None else None for uid, role in roles.items()}


def _revoke_role_changes(services: RealmServices, trepo: Any, before: dict[str, str | None], actor: str) -> None:
    """Any role change of a local user ends that user's sessions, so the new role starts with a fresh sign-in
    (and MFA, when the new role needs it)."""
    after = _local_roles(trepo)
    for user_id in sorted(set(before) | set(after)):
        if before.get(user_id) != after.get(user_id):
            revoke_user_sessions(services, trepo, user_id, "role_changed")


def _user_body(trepo: Any, user: Any, now: Any) -> dict[str, Any]:
    mapping = next((m for m in trepo.role_mappings.list() if m.name == _local_mapping_name(user.username)), None)
    return {"id": user.id, "username": user.username, "email": user.email, "status": user.status,
            "role": mapping.roles[0] if mapping is not None else None, "mfa_enrolled": user.mfa.totp_enrolled,
            "must_change_password": user.must_change_password,
            "locked": bool(user.locked_until and user.locked_until > now), "last_login_at": user.last_login_at,
            "created_at": user.created_at}


def operator_names(repo: Any) -> set[str]:
    """User names (lower case) of the platform operators: the ``operators`` of every platform native realm."""
    return {str(n).lower() for r in repo.platform.realms.list_platform() if r.type == "native"
            for n in (r.config.get("operators") or [])}


def _hidden(repo: Any, ctx: TenantContext) -> set[str]:
    """Platform operator accounts are local users of the default tenant, but they belong to the platform chain:
    the default tenant's admin routes treat them as nonexistent (404), like any other cross-scope resource."""
    return operator_names(repo) if ctx.tenant_id == DEFAULT_TENANT_ID else set()


@router.get("/users")
def list_users(ctx: TenantContext = Depends(require(Permission.admin)), repo: Any = Depends(get_repository),
               services: RealmServices = Depends(get_realm_services)):
    trepo = repo.for_tenant(ctx)
    hidden = _hidden(repo, ctx)
    return {"items": [_user_body(trepo, u, services.clock()) for u in trepo.local_users.list()
                      if u.username.lower() not in hidden]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: UserIn, ctx: TenantContext = Depends(require(Permission.admin)),
                repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    if payload.username.lower() in _hidden(repo, ctx):
        raise _conflict()  # a platform operator name is reserved
    one_time = None if payload.password else passwords.generate_one_time_password()
    try:
        password_hash = passwords.hash_password(payload.password or one_time or "")
    except passwords.PasswordPolicyError as exc:
        raise _unprocessable(exc, "weak_password") from None
    trepo = repo.for_tenant(ctx)
    expires = services.clock() + ONE_TIME_PASSWORD_TTL
    user = _guard(lambda: trepo.local_users.create(payload.username, payload.email, password_hash, True, expires))
    if payload.role:
        _guard(lambda: _set_user_role(trepo, user, payload.role))
    body = _user_body(trepo, user, services.clock())
    if one_time:
        body["one_time_password"] = one_time  # shown once; the user must change it at first login
    return body


def _own_user(trepo: Any, user_id: str, hidden: set[str] | None = None) -> Any:
    user = trepo.local_users.get(user_id)
    if user is None or user.username.lower() in (hidden or set()):
        raise not_found()
    return user


@router.put("/users/{user_id}")
def update_user(user_id: str, payload: UserUpdate, ctx: TenantContext = Depends(require(Permission.admin)),
                repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    check_body_tenant(ctx, payload.tenant_id)
    trepo = repo.for_tenant(ctx)
    user = _own_user(trepo, user_id, _hidden(repo, ctx))
    one_time = None
    if payload.status is not None and payload.status != user.status:
        _guard(lambda: trepo.local_users.set_status(user.id, payload.status))
        if payload.status == "disabled":
            revoke_user_sessions(services, trepo, user.id, "user_disabled")
    if payload.role is not None:
        before = _local_roles(trepo)
        _guard(lambda: _set_user_role(trepo, user, payload.role))
        _revoke_role_changes(services, trepo, before, ctx.user_id)
    if payload.reset_password:
        one_time = passwords.generate_one_time_password()
        LoginService(services).set_password(
            repo.platform.tenants.get(ctx.tenant_id), user, one_time, ctx.user_id, True, "auth.password_reset")
    body = _user_body(trepo, _own_user(trepo, user_id, _hidden(repo, ctx)), services.clock())
    if one_time:
        body["one_time_password"] = one_time
    return body


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                repo: Any = Depends(get_repository),
                services: RealmServices = Depends(get_realm_services)) -> Response:
    """Users are never removed from the table (audit and sessions refer to them): the account is disabled, its
    sessions are revoked and its role mapping is deleted."""
    trepo = repo.for_tenant(ctx)
    user = _own_user(trepo, user_id, _hidden(repo, ctx))
    _guard(lambda: trepo.local_users.set_status(user.id, "disabled"))
    revoke_user_sessions(services, trepo, user.id, "user_deleted")
    _guard(lambda: _set_user_role(trepo, user, None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/users/{user_id}/lock")
def lock_user(user_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
              repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    """An administrator locks an account on purpose (failed sign-ins never do): it cannot sign in and its sessions
    end at once, until an administrator unlocks it."""
    trepo = repo.for_tenant(ctx)
    user = _own_user(trepo, user_id, _hidden(repo, ctx))
    updated = _guard(lambda: trepo.local_users.lock(user.id, services.clock() + MANUAL_LOCK))
    revoke_user_sessions(services, trepo, user.id, "user_locked")
    return _user_body(trepo, updated, services.clock())


@router.post("/users/{user_id}/unlock")
def unlock_user(user_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    trepo = repo.for_tenant(ctx)
    user = _own_user(trepo, user_id, _hidden(repo, ctx))
    updated = _guard(lambda: trepo.local_users.clear_lock(user.id))
    return _user_body(trepo, updated, services.clock())


# -- discovery and keys (unauthenticated) -----------------------------------------------------------------------


@router.get("/discover")
def discover(request: Request, email: str | None = None, tenant: str | None = None,
             login: LoginService = Depends(_service)) -> dict[str, Any]:
    _flow(lambda: login._throttle("discover:" + _address(request, login.s)))
    return login.discover(email, tenant)


@router.get("/jwks")
def jwks(response: Response, services: RealmServices = Depends(get_realm_services)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "public, max-age=60"
    try:
        return services.signer.public_jwks()
    except SigningUnavailable:
        return {"keys": []}


# -- login, refresh, logout, MFA, password ----------------------------------------------------------------------


@router.post("/login")
def login_route(payload: LoginBody, request: Request, login: LoginService = Depends(_service)) -> dict[str, Any]:
    return _flow(lambda: login.login(_address(request, login.s), payload.username, payload.password, payload.tenant,
                                     payload.new_password))


@router.post("/refresh")
def refresh_route(payload: RefreshBody, request: Request, login: LoginService = Depends(_service)):
    return _flow(lambda: login.refresh(_address(request, login.s), payload.refresh_token))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout_route(payload: RefreshBody, login: LoginService = Depends(_service)) -> Response:
    _flow(lambda: login.logout(payload.refresh_token))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _mfa_actor(request: Request, body: MfaBody, authorization: str | None, authenticator: Authenticator,
               login: LoginService) -> tuple[Any, Any, str | None]:
    """``(tenant, local user, session id)`` for an MFA step: from the step token (no session yet), or from a
    signed-in session that was refused with ``mfa_required``. Only a session that DPE itself issued to a local user
    of a native realm of this tenant counts: an external OIDC or JWT identity gets 404, even when its ``sub`` equals
    a local user id."""
    if body.mfa_token:
        tenant, user, _, _ = _flow(lambda: login.read_pending(body.mfa_token))
        return tenant, user, None
    if authorization is None:
        raise unauthorized()
    try:
        ctx = authenticator.authenticate(authorization)
    except MfaRequiredError as exc:
        if exc.context is None:
            raise unauthorized() from None
        ctx = exc.context
    except AuthenticationError:
        raise unauthorized() from None
    query_tenant = request.query_params.get("tenant_id")
    if query_tenant is not None and query_tenant != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    if ctx.is_suspended and request.method not in SAFE_METHODS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_suspended")
    try:
        claims = peek_claims(bearer_token(authorization))
    except AuthenticationError:
        raise unauthorized() from None
    if claims.get("iss") != login.s.issuer or claims.get("token_use") != "access":
        raise not_found()
    tenant = login.repo.platform.tenants.get(ctx.tenant_id)
    trepo = login.repo.for_tenant(ctx)
    user = trepo.local_users.get(ctx.user_id)
    session = trepo.auth_sessions.get(str(claims.get("sid", "")))
    realm = trepo.realms.get(session.realm_id) if session is not None else None
    if (tenant is None or user is None or session is None or session.status != "active"
            or session.user_id != user.id or realm is None or realm.type != "native"):
        raise not_found()
    return tenant, user, session.id


@router.post("/mfa/enroll")
def mfa_enroll(payload: MfaBody, request: Request, authorization: str | None = Header(default=None),
               authenticator: Authenticator = Depends(get_authenticator), login: LoginService = Depends(_service)):
    _flow(lambda: login._throttle(_address(request, login.s)))
    tenant, user, _ = _mfa_actor(request, payload, authorization, authenticator, login)
    return _flow(lambda: login.enroll_mfa(tenant, user))


@router.post("/mfa/verify")
def mfa_verify(payload: MfaBody, request: Request, authorization: str | None = Header(default=None),
               authenticator: Authenticator = Depends(get_authenticator), login: LoginService = Depends(_service)):
    if payload.mfa_token:
        return _flow(lambda: login.verify_mfa(_address(request, login.s), payload.mfa_token, payload.code,
                                              payload.recovery_code))
    tenant, user, session_id = _mfa_actor(request, payload, authorization, authenticator, login)
    codes = _flow(lambda: login.step_up(_address(request, login.s), tenant, user, str(session_id), payload.code,
                                        payload.recovery_code))
    return {"step": "enrolled", "recovery_codes": codes} if codes is not None else {"step": "verified"}


def _is_operator(repo: Any, ctx: TenantContext, user: Any) -> bool:
    """True for a platform operator account (a local user of the default tenant listed in a platform realm)."""
    return ctx.tenant_id == DEFAULT_TENANT_ID and user.username.lower() in operator_names(repo)
@router.get("/mfa/status")
def mfa_status(ctx: TenantContext = Depends(require(Permission.read)), repo: Any = Depends(get_repository),
               login: LoginService = Depends(_service)):
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    user = repo.for_tenant(ctx).local_users.get(ctx.user_id)
    if tenant is None or user is None:
        raise not_found()
    return login.mfa_status(tenant, user, ctx.role, _is_operator(repo, ctx, user))


@router.post("/mfa/disable", status_code=status.HTTP_204_NO_CONTENT)
def mfa_disable(payload: MfaBody, request: Request, authorization: str | None = Header(default=None),
                ctx: TenantContext = Depends(require(Permission.read)),
                repo: Any = Depends(get_repository), login: LoginService = Depends(_service)) -> Response:
    check_body_tenant(ctx, payload.tenant_id)
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    user = repo.for_tenant(ctx).local_users.get(ctx.user_id)
    if tenant is None or user is None:
        raise not_found()
    try:
        keep = str(peek_claims(bearer_token(authorization)).get("sid", "")) or None
    except AuthenticationError:
        keep = None
    _flow(lambda: login.disable_mfa(_address(request, login.s), tenant, user, ctx.role, payload.code,
                                    payload.recovery_code, _is_operator(repo, ctx, user), keep))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password/change", status_code=status.HTTP_204_NO_CONTENT)
def change_password(payload: PasswordChangeBody, request: Request,
                    ctx: TenantContext = Depends(require(Permission.read)),
                    repo: Any = Depends(get_repository), login: LoginService = Depends(_service)) -> Response:
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    user = repo.for_tenant(ctx).local_users.get(ctx.user_id)
    if tenant is None or user is None:
        raise not_found()
    _flow(lambda: login.change_password(tenant, user, payload.current_password, payload.new_password,
                                        _address(request, login.s)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- platform chain (operators) ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlatformContext:
    user_id: str


def platform_ctx(authorization: str | None = Header(default=None),
                 services: RealmServices = Depends(get_realm_services)) -> PlatformContext:
    """Accepts only a DPE-signed token with audience ``dpe-platform`` for a listed operator whose session is live
    and passed MFA. A platform token is never accepted by ``tenant_ctx``, and a tenant token is never accepted here."""
    try:
        token = bearer_token(authorization)
        claims = PyJwtVerifier(StaticKeys(services.signer.verification_keys)).verify(  # type: ignore[arg-type]
            token, services.issuer or "", PLATFORM_AUDIENCE)
        if claims.get("token_use") != "access":
            raise ValueError("not an access token")
        tenant = services.repo.platform.tenants.get(DEFAULT_TENANT_ID)
        live = load_live_session(services, tenant, str(claims.get("sid", "")), str(claims["sub"]), platform=True)
    except Exception:
        raise unauthorized() from None
    if not live.mfa_verified:
        raise mfa_required()  # operators are admins: the session must have passed the second factor
    return PlatformContext(user_id=live.user.id)


@router.post("/platform/login")
def platform_login(payload: LoginBody, request: Request, login: LoginService = Depends(_service)):
    return _flow(lambda: login.login(_address(request, login.s), payload.username, payload.password, None,
                                     payload.new_password, platform=True))


@router.get("/platform/realms")
def list_platform_realms(_: PlatformContext = Depends(platform_ctx), repo: Any = Depends(get_repository)):
    return {"items": [_realm_body(r) for r in repo.platform.realms.list_platform()]}


@router.post("/platform/realms", status_code=status.HTTP_201_CREATED)
def create_platform_realm(payload: RealmIn, who: PlatformContext = Depends(platform_ctx),
                          repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    validate_config(payload.type, payload.config, services, None)
    realm = _guard(lambda: repo.platform.realms.create_platform(
        payload.type, payload.name, payload.config, payload.enabled, payload.order))
    default = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if default is not None:
        try:
            repo.for_tenant(system_ctx(default, who.user_id)).audit.append(
                "auth_realm.platform_created", "auth_realm", realm.id, {"type": realm.type, "name": realm.name})
        except TenantSuspendedError:
            pass
    return _realm_body(realm)


class PlatformUserUpdate(BaseModel):
    status: Literal["active", "disabled"] | None = None
    reset_password: bool = False


def _operator(repo: Any, user_id: str) -> tuple[Any, Any, Any]:
    """``(default tenant, tenant-bound repo, user)`` for a platform operator account, else 404."""
    default = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if default is None:
        raise not_found()
    trepo = repo.for_tenant(system_ctx(default))
    user = trepo.local_users.get(user_id)
    if user is None or user.username.lower() not in operator_names(repo):
        raise not_found()
    return default, trepo, user


def _operator_body(user: Any, now: Any) -> dict[str, Any]:
    return {"id": user.id, "username": user.username, "status": user.status, "mfa_enrolled": user.mfa.totp_enrolled,
            "must_change_password": user.must_change_password,
            "locked": bool(user.locked_until and user.locked_until > now), "last_login_at": user.last_login_at,
            "created_at": user.created_at}


@router.get("/platform/users")
def list_platform_users(_: PlatformContext = Depends(platform_ctx), repo: Any = Depends(get_repository),
                        services: RealmServices = Depends(get_realm_services)):
    default = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if default is None:
        return {"items": []}
    names = operator_names(repo)
    users = repo.for_tenant(system_ctx(default)).local_users.list()
    return {"items": [_operator_body(u, services.clock()) for u in users if u.username.lower() in names]}


@router.put("/platform/users/{user_id}")
def update_platform_user(user_id: str, payload: PlatformUserUpdate, who: PlatformContext = Depends(platform_ctx),
                         repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    default, _, user = _operator(repo, user_id)
    trepo = repo.for_tenant(system_ctx(default, who.user_id))
    one_time = None
    if payload.status is not None and payload.status != user.status:
        _guard(lambda: trepo.local_users.set_status(user.id, payload.status))
        if payload.status == "disabled":
            revoke_user_sessions(services, trepo, user.id, "user_disabled")
    if payload.reset_password:
        one_time = passwords.generate_one_time_password()
        LoginService(services).set_password(default, user, one_time, who.user_id, True, "auth.password_reset")
    body = _operator_body(_operator(repo, user_id)[2], services.clock())
    if one_time:
        body["one_time_password"] = one_time
    return body


@router.post("/platform/users/{user_id}/unlock")
def unlock_platform_user(user_id: str, who: PlatformContext = Depends(platform_ctx),
                         repo: Any = Depends(get_repository), services: RealmServices = Depends(get_realm_services)):
    default, _, user = _operator(repo, user_id)
    updated = _guard(lambda: repo.for_tenant(system_ctx(default, who.user_id)).local_users.clear_lock(user.id))
    return _operator_body(updated, services.clock())


__all__ = ["PlatformContext", "operator_names", "platform_ctx", "router"]
