"""In-memory repositories for authentication realms (contract version 1.9.0). Wired by memory.py.
Platform rows (``tenant_id`` None) are reachable only through ``InMemoryPlatformRepository``.
"""

from __future__ import annotations
import copy
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4
from dpe_store.models import SecretRef
from dpe_store.models_ext import (
    PLATFORM_SECRET_SCOPE,
    RAW_SECRET_KEYS,
    REALM_ROLES,
    REALM_TYPES,
    AuthRealm,
    AuthSession,
    LocalUser,
    LocalUserMfa,
    RoleMapping,
    SigningKey,
)
from dpe_store.protocol import ConflictError, StoreError

if TYPE_CHECKING:  # memory.py imports this module, so the scope type is only needed for annotations
    from dpe_store.memory import _Data, _Scope
REALM_UPDATABLE = frozenset({"name", "enabled", "config", "order"})
MAPPING_UPDATABLE = frozenset({"name", "enabled", "roles", "rules"})
PREVIOUS_HASH_LIMIT = 20
BINDING_TYPES = frozenset({"oidc", "jwt"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


def binding_key(realm_type: str, config: dict[str, Any]) -> tuple[str, str] | None:
    """The globally unique ``(lower(issuer), audience)`` of an oidc or jwt realm, or None when it has none."""
    if realm_type not in BINDING_TYPES:
        return None
    issuer, audience = config.get("issuer"), config.get("audience")
    if isinstance(issuer, str) and issuer and isinstance(audience, str) and audience:
        return issuer.lower(), audience
    return None


def check_realm_input(realm_type: str, name: str, config: dict[str, Any], scope_id: str) -> dict[str, Any]:
    """Validate a realm and return a private copy of its config. ``scope_id`` is the tenant id, or
    ``PLATFORM_SECRET_SCOPE`` for a platform realm. Secrets must be ``SecretRef`` dicts of that scope."""
    if realm_type not in REALM_TYPES:
        raise ValueError("unknown realm type")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("realm name must not be blank")
    return check_config(config, scope_id)


def check_config(config: dict[str, Any], scope_id: str) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    for key, value in config.items():
        if key.lower() in RAW_SECRET_KEYS and not isinstance(value, dict):
            raise ValueError("config must hold secret references, not secret values")
        if isinstance(value, dict) and {"backend", "name", "scope"} <= value.keys():
            ref = SecretRef(**value)
            if ref.scope != scope_id:
                raise StoreError("secret reference scope does not match tenant")
    return copy.deepcopy(config)


def check_roles(roles: list[str]) -> list[str]:
    if not isinstance(roles, list) or not roles or any(r not in REALM_ROLES for r in roles):
        raise ValueError("roles must be a non-empty list of viewer, builder, approver or admin")
    return list(dict.fromkeys(roles))


def check_ref_scope(ref: SecretRef | None, scope_id: str) -> None:
    if ref is not None and ref.scope != scope_id:
        raise StoreError("secret reference scope does not match tenant")


def _realm_sort(realm: AuthRealm) -> tuple[int, datetime, str]:
    return realm.order, realm.created_at, realm.id


def binding_taken(data: _Data, key: tuple[str, str] | None, except_id: str | None = None) -> bool:
    """True when another realm of any tenant already holds the binding. Callers raise a generic error."""
    if key is None:
        return False
    return any(
        binding_key(r.type, r.config) == key and r.id != except_id
        for r in data.table("auth_realms").values()
        if isinstance(r, AuthRealm)
    )


def new_realm(
    data: _Data,
    tenant_id: str | None,
    realm_type: str,
    name: str,
    config: dict[str, Any],
    enabled: bool,
    order: int | None,
) -> AuthRealm:
    """Create and store a realm after the uniqueness checks. Caller holds the data lock."""
    siblings = [r for r in data.table("auth_realms").values() if isinstance(r, AuthRealm) and r.tenant_id == tenant_id]
    if any(r.name.lower() == name.lower() for r in siblings):
        raise ConflictError("realm name already exists")
    if binding_taken(data, binding_key(realm_type, config)):
        raise ConflictError("realm binding already in use")
    next_order = max((r.order for r in siblings), default=-1) + 1
    realm = AuthRealm(
        id=_new_id(),
        tenant_id=tenant_id,
        created_at=_now(),
        type=realm_type,
        name=name,
        order=next_order if order is None else order,
        enabled=enabled,
        config=config,
    )
    data.table("auth_realms")[realm.id] = realm
    return realm


class _RealmRepo:
    TABLE = "auth_realms"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(
        self, type: str, name: str, config: dict[str, Any] | None = None, enabled: bool = True, order: int | None = None
    ) -> AuthRealm:
        cfg = check_realm_input(type, name, config or {}, self.s.tenant_id)

        def op() -> AuthRealm:
            realm = new_realm(self.s.data, self.s.tenant_id, type, name, cfg, enabled, order)
            self.s.audit("auth_realm.created", "auth_realm", realm.id, {"type": type, "name": name})
            return realm

        return self.s.mutate(op)

    def get(self, realm_id: str) -> AuthRealm | None:
        return self.s.get(self.TABLE, realm_id, AuthRealm)

    def list(self) -> list[AuthRealm]:
        return sorted(self.s.list(self.TABLE, AuthRealm), key=_realm_sort)

    def update(self, realm_id: str, **fields: Any) -> AuthRealm | None:
        if not fields.keys() <= REALM_UPDATABLE:
            raise ValueError("unknown realm field")

        def op() -> AuthRealm | None:
            realm = self.get(realm_id)
            if realm is None:
                return None
            changes = dict(fields)
            if "config" in changes:
                changes["config"] = check_config(changes["config"], self.s.tenant_id)
            if "name" in changes:
                if not isinstance(changes["name"], str) or not changes["name"].strip():
                    raise ValueError("realm name must not be blank")
                if any(r.id != realm.id and r.name.lower() == changes["name"].lower() for r in self.list()):
                    raise ConflictError("realm name already exists")
            updated = realm.model_copy(update={**changes, "updated_at": _now()})
            AuthRealm.model_validate(updated.model_dump())
            if binding_taken(self.s.data, binding_key(updated.type, updated.config), realm.id):
                raise ConflictError("realm binding already in use")
            self.s.put(self.TABLE, updated)
            self.s.audit("auth_realm.updated", "auth_realm", realm.id, {"fields": sorted(fields)})
            return updated

        return self.s.mutate(op)

    def delete(self, realm_id: str) -> bool:
        def op() -> bool:
            realm = self.get(realm_id)
            if realm is None:
                return False
            del self.s.data.table(self.TABLE)[realm.id]
            self.s.audit("auth_realm.deleted", "auth_realm", realm.id, {"type": realm.type, "name": realm.name})
            return True

        return self.s.mutate(op)

    def reorder(self, ids: list[str]) -> bool:
        def op() -> bool:
            mine = {r.id: r for r in self.list()}
            if len(set(ids)) != len(ids) or any(i not in mine for i in ids):
                return False
            rest = [r.id for r in self.list() if r.id not in ids]
            for position, realm_id in enumerate([*ids, *rest]):
                self.s.put(self.TABLE, mine[realm_id].model_copy(update={"order": position, "updated_at": _now()}))
            self.s.audit("auth_realm.reordered", "auth_realm", "order", {"count": len(ids)})
            return True

        return self.s.mutate(op)


class _RoleMappingRepo:
    TABLE = "role_mappings"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, roles: list[str], rules: dict[str, Any], enabled: bool = True) -> RoleMapping:
        if not isinstance(name, str) or not name.strip() or not isinstance(rules, dict):
            raise ValueError("a mapping needs a name and rules object")
        checked = check_roles(roles)

        def op() -> RoleMapping:
            if any(m.name.lower() == name.lower() for m in self.list()):
                raise ConflictError("role mapping name already exists")
            mapping = RoleMapping(
                id=_new_id(),
                tenant_id=self.s.tenant_id,
                created_at=_now(),
                name=name,
                enabled=enabled,
                roles=checked,
                rules=copy.deepcopy(rules),
            )
            self.s.put(self.TABLE, mapping)
            self.s.audit("role_mapping.created", "role_mapping", mapping.id, {"name": name, "roles": checked})
            return mapping

        return self.s.mutate(op)

    def get(self, mapping_id: str) -> RoleMapping | None:
        return self.s.get(self.TABLE, mapping_id, RoleMapping)

    def list(self) -> list[RoleMapping]:
        return self.s.list(self.TABLE, RoleMapping)

    def update(self, mapping_id: str, **fields: Any) -> RoleMapping | None:
        if not fields.keys() <= MAPPING_UPDATABLE:
            raise ValueError("unknown role mapping field")
        changes = dict(fields)
        if "roles" in changes:
            changes["roles"] = check_roles(changes["roles"])
        if "rules" in changes:
            if not isinstance(changes["rules"], dict):
                raise ValueError("rules must be an object")
            changes["rules"] = copy.deepcopy(changes["rules"])

        def op() -> RoleMapping | None:
            mapping = self.get(mapping_id)
            if mapping is None:
                return None
            if "name" in changes and any(
                m.id != mapping.id and m.name.lower() == str(changes["name"]).lower() for m in self.list()
            ):
                raise ConflictError("role mapping name already exists")
            updated = mapping.model_copy(update={**changes, "updated_at": _now()})
            RoleMapping.model_validate(updated.model_dump())
            self.s.put(self.TABLE, updated)
            self.s.audit("role_mapping.updated", "role_mapping", mapping.id, {"fields": sorted(fields)})
            return updated

        return self.s.mutate(op)

    def delete(self, mapping_id: str) -> bool:
        def op() -> bool:
            mapping = self.get(mapping_id)
            if mapping is None:
                return False
            del self.s.data.table(self.TABLE)[mapping.id]
            self.s.audit("role_mapping.deleted", "role_mapping", mapping.id, {"name": mapping.name})
            return True

        return self.s.mutate(op)


class _LocalUserRepo:
    TABLE = "local_users"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, username: str, email: str, password_hash: str, must_change_password: bool = False,
               password_expires_at: datetime | None = None, status: str = "active") -> LocalUser:
        if not isinstance(username, str) or not username.strip() or not password_hash:
            raise ValueError("a local user needs a username and a password hash")

        def op() -> LocalUser:
            if self.get_by_username(username) is not None:
                raise ConflictError("username already exists")
            user = LocalUser(
                id=_new_id(),
                tenant_id=self.s.tenant_id,
                created_at=_now(),
                username=username,
                email=email,
                password_hash=password_hash,
                must_change_password=must_change_password,
                password_expires_at=password_expires_at if must_change_password else None,
                status=status,
            )
            self.s.put(self.TABLE, user)
            self.s.audit("local_user.created", "local_user", user.id, {"username": username})
            return user

        return self.s.mutate(op)

    def get(self, user_id: str) -> LocalUser | None:
        return self.s.get(self.TABLE, user_id, LocalUser)

    def get_by_username(self, username: str) -> LocalUser | None:
        return next((u for u in self.list() if u.username.lower() == str(username).lower()), None)

    def list(self) -> list[LocalUser]:
        return self.s.list(self.TABLE, LocalUser)

    def _change(
        self, user_id: str, action: str, changes: dict[str, Any], metadata: dict[str, Any] | None = None
    ) -> LocalUser | None:
        def op() -> LocalUser | None:
            user = self.get(user_id)
            if user is None:
                return None
            updated = user.model_copy(update={**changes, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit(action, "local_user", user.id, metadata)
            return updated

        return self.s.mutate(op)

    def update_password(self, user_id: str, password_hash: str, must_change_password: bool = False,
                        password_expires_at: datetime | None = None) -> LocalUser | None:
        if not password_hash:
            raise ValueError("password hash must not be blank")
        return self._change(
            user_id,
            "local_user.password_changed",
            {
                "password_hash": password_hash,
                "must_change_password": must_change_password,
                "password_expires_at": password_expires_at if must_change_password else None,
                "failed_attempts": 0,
                "locked_until": None,
            },
        )

    def record_failure(self, user_id: str) -> LocalUser | None:
        def op() -> LocalUser | None:
            user = self.get(user_id)
            return (
                None
                if user is None
                else self._change(
                    user_id,
                    "local_user.login_failed",
                    {"failed_attempts": user.failed_attempts + 1},
                    {"failed_attempts": user.failed_attempts + 1},
                )
            )

        return self.s.mutate(op)

    def record_success(self, user_id: str) -> LocalUser | None:
        return self._change(
            user_id, "local_user.login_succeeded", {"failed_attempts": 0, "locked_until": None, "last_login_at": _now()}
        )

    def lock(self, user_id: str, until: datetime) -> LocalUser | None:
        return self._change(user_id, "local_user.locked", {"locked_until": until}, {"until": until.isoformat()})

    def clear_lock(self, user_id: str) -> LocalUser | None:
        return self._change(user_id, "local_user.unlocked", {"failed_attempts": 0, "locked_until": None})

    def set_mfa(
        self, user_id: str, totp_ref: SecretRef | None, totp_enrolled: bool, recovery_hashes: list[str]
    ) -> LocalUser | None:
        check_ref_scope(totp_ref, self.s.tenant_id)
        mfa = LocalUserMfa(totp_ref=totp_ref, totp_enrolled=totp_enrolled, recovery_hashes=list(recovery_hashes))
        return self._change(
            user_id,
            "local_user.mfa_changed",
            {"mfa": mfa},
            {"totp_enrolled": totp_enrolled, "recovery_codes": len(recovery_hashes)},
        )

    def set_status(self, user_id: str, status: str) -> LocalUser | None:
        if status not in ("active", "disabled", "pending_delivery"):
            raise ValueError("status must be active, disabled or pending_delivery")
        return self._change(user_id, "local_user.status_changed", {"status": status}, {"status": status})

    def consume_recovery_code(self, user_id: str, code_hash: str) -> bool:
        def op() -> bool:
            user = self.get(user_id)
            remaining = _without(user.mfa.recovery_hashes, code_hash) if user is not None else None
            if user is None or remaining is None:
                return False
            mfa = user.mfa.model_copy(update={"recovery_hashes": remaining})
            self._change(user_id, "local_user.mfa_changed", {"mfa": mfa},
                         {"totp_enrolled": mfa.totp_enrolled, "recovery_codes": len(remaining)})
            return True

        return self.s.mutate(op)


def _without(hashes: list[str], code_hash: str) -> list[str] | None:
    """``hashes`` minus the one equal to ``code_hash`` (constant-time compare), or None when none matches."""
    import hmac

    hit = None
    for index, stored in enumerate(hashes):
        if isinstance(stored, str) and hmac.compare_digest(stored, code_hash):
            hit = index
    if hit is None:
        return None
    return [h for i, h in enumerate(hashes) if i != hit]


class _SessionRepo:
    TABLE = "auth_sessions"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create_family(self, user_id: str, realm_id: str, token_hash: str, expires_at: datetime,
                      mfa_verified: bool = False, signing_kid: str | None = None) -> AuthSession:
        def op() -> AuthSession:
            sid = _new_id()
            session = AuthSession(
                id=sid,
                tenant_id=self.s.tenant_id,
                created_at=_now(),
                family_id=sid,
                user_id=user_id,
                realm_id=realm_id,
                current_token_hash=token_hash,
                mfa_verified=mfa_verified,
                signing_kid=signing_kid,
                expires_at=expires_at,
            )
            self.s.put(self.TABLE, session)
            self.s.audit("auth_session.created", "auth_session", sid, {"user_id": user_id, "realm_id": realm_id})
            return session

        return self.s.mutate(op)

    def get(self, family_id: str) -> AuthSession | None:
        return self.s.get(self.TABLE, family_id, AuthSession)

    def get_by_hash(self, token_hash: str) -> AuthSession | None:
        return next((x for x in self.s.list(self.TABLE, AuthSession) if x.current_token_hash == token_hash), None)

    def rotate(self, presented_hash: str, new_hash: str) -> tuple[str, AuthSession | None]:
        """Rotation is routine bookkeeping and appends no audit event. A reuse revokes the family and does."""

        def op() -> tuple[str, AuthSession | None]:
            live = [x for x in self.s.list(self.TABLE, AuthSession) if x.status == "active" and x.expires_at > _now()]
            hit = next((x for x in live if x.current_token_hash == presented_hash), None)
            if hit is not None:
                previous = [*hit.previous_hashes, hit.current_token_hash][-PREVIOUS_HASH_LIMIT:]
                updated = hit.model_copy(
                    update={"current_token_hash": new_hash, "previous_hashes": previous, "updated_at": _now()}
                )
                self.s.put(self.TABLE, updated)
                return "ok", updated
            stale = next((x for x in live if presented_hash in x.previous_hashes), None)
            if stale is None:
                return "unknown", None
            revoked = stale.model_copy(update={"status": "revoked", "revoked_reason": "reuse", "updated_at": _now()})
            self.s.put(self.TABLE, revoked)
            self.s.audit("auth_session.reuse_detected", "auth_session", stale.id, {"user_id": stale.user_id})
            return "reuse", revoked

        return self.s.mutate(op)

    def set_meta(self, family_id: str, mfa_verified: bool | None = None,
                 signing_kid: str | None = None) -> AuthSession | None:
        changes: dict[str, Any] = {}
        if mfa_verified is not None:
            changes["mfa_verified"] = mfa_verified
        if signing_kid is not None:
            changes["signing_kid"] = signing_kid

        def op() -> AuthSession | None:
            session = self.s.get(self.TABLE, family_id, AuthSession)
            if session is None or session.status != "active" or not changes:
                return None
            updated = session.model_copy(update={**changes, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            return updated

        return self.s.mutate(op)

    def revoke_family(self, family_id: str, reason: str = "logout") -> bool:
        def op() -> bool:
            session = self.s.get(self.TABLE, family_id, AuthSession)
            if session is None:
                return False
            if session.status == "active":
                self.s.put(
                    self.TABLE,
                    session.model_copy(update={"status": "revoked", "revoked_reason": reason, "updated_at": _now()}),
                )
                self.s.audit("auth_session.revoked", "auth_session", session.id, {"reason": reason})
            return True

        return self.s.mutate(op)

    def revoke_user(self, user_id: str, reason: str = "password_changed", except_id: str | None = None) -> int:
        def op() -> int:
            active = [x for x in self.s.list(self.TABLE, AuthSession) if x.user_id == user_id and x.status == "active"
                      and x.id != except_id]
            for session in active:
                self.s.put(
                    self.TABLE,
                    session.model_copy(update={"status": "revoked", "revoked_reason": reason, "updated_at": _now()}),
                )
            if active:
                self.s.audit(
                    "auth_session.user_revoked", "local_user", user_id, {"reason": reason, "sessions": len(active)}
                )
            return len(active)

        return self.s.mutate(op)


class _PlatformRealmRepo:
    """Cross-tenant realm access. Platform realms have no tenant audit chain, so these writes append no event."""

    TABLE = "auth_realms"

    def __init__(self, data: _Data) -> None:
        self.d = data

    def _all(self) -> list[AuthRealm]:
        return [r for r in self.d.table(self.TABLE).values() if isinstance(r, AuthRealm)]

    def find_by_binding(self, issuer: str, audience: str) -> AuthRealm | None:
        key = (str(issuer).lower(), audience)
        return next((r for r in sorted(self._all(), key=_realm_sort) if binding_key(r.type, r.config) == key), None)

    def list_for_tenant(self, tenant_id: str) -> list[AuthRealm]:
        return sorted((r for r in self._all() if r.tenant_id == tenant_id), key=_realm_sort)

    def list_platform(self) -> list[AuthRealm]:
        return sorted((r for r in self._all() if r.tenant_id is None), key=_realm_sort)

    def create_platform(
        self, type: str, name: str, config: dict[str, Any] | None = None, enabled: bool = True, order: int | None = None
    ) -> AuthRealm:
        cfg = check_realm_input(type, name, config or {}, PLATFORM_SECRET_SCOPE)
        with self.d.lock:
            return new_realm(self.d, None, type, name, cfg, enabled, order)


class _SigningKeyRepo:
    def __init__(self, data: _Data) -> None:
        self.d = data
        self.keys: dict[str, SigningKey] = {}

    def create(
        self, kid: str, secret_ref: SecretRef, not_before: datetime, retire_after: datetime | None = None
    ) -> SigningKey:
        check_ref_scope(secret_ref, PLATFORM_SECRET_SCOPE)
        with self.d.lock:
            if kid in self.keys:
                raise ConflictError("signing key already exists")
            key = SigningKey(
                id=_new_id(),
                created_at=_now(),
                kid=kid,
                secret_ref=secret_ref,
                not_before=not_before,
                retire_after=retire_after,
            )
            self.keys[kid] = key
            return key

    def get_by_kid(self, kid: str) -> SigningKey | None:
        return self.keys.get(kid)

    def list(self) -> list[SigningKey]:
        return sorted(self.keys.values(), key=lambda k: (k.created_at, k.id))

    def set_status(self, kid: str, status: str, retire_after: datetime | None = None) -> SigningKey | None:
        if status not in ("active", "retiring", "retired"):
            raise ValueError("status must be active, retiring or retired")
        with self.d.lock:
            key = self.keys.get(kid)
            if key is None:
                return None
            changes: dict[str, Any] = {"status": status}
            if retire_after is not None:
                changes["retire_after"] = retire_after
            self.keys[kid] = key.model_copy(update=changes)
            return self.keys[kid]
