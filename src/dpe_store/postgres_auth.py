"""PostgreSQL repositories for authentication realms (contract version 1.9.0). Wired by postgres.py.
Same behavior as ``memory_auth.py``. Tenant rows are read and written through the tenant-bound ``_Scope`` (forced RLS
is the second layer). Platform rows (``auth_realms.tenant_id`` NULL, ``auth_signing_keys``) are reached only through
the platform role.
"""

from __future__ import annotations
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterator
from uuid import UUID, uuid4
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from dpe_store.memory_auth import (
    MAPPING_UPDATABLE,
    _without,
    PREVIOUS_HASH_LIMIT,
    REALM_UPDATABLE,
    check_config,
    check_ref_scope,
    check_realm_input,
    check_roles,
)
from dpe_store.models import SecretRef
from dpe_store.models_ext import (
    PLATFORM_SECRET_SCOPE,
    AuthRealm,
    AuthSession,
    LocalUser,
    LocalUserMfa,
    RoleMapping,
    SigningKey,
)
from dpe_store.protocol import ConflictError

if TYPE_CHECKING:  # postgres.py imports this module, so these are only needed for annotations
    from dpe_store.postgres import PostgresRepository, _Scope
REALM_ORDER = '"order", created_at, id'


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


def _uid(value: str | None) -> str | None:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError):
        return None


def _build(cls: type, row: Any) -> Any:
    from dpe_store.postgres import _build as build

    return build(cls, row)


@contextmanager
def _conflicts() -> Iterator[None]:
    """Map a unique violation to a generic ``ConflictError`` that names no other tenant."""
    from dpe_store.postgres import _sqlstate

    try:
        yield
    except DBAPIError as exc:
        state, constraint = _sqlstate(exc)
        if state != "23505":
            raise
        if constraint == "ux_auth_realms_binding":
            raise ConflictError("realm binding already in use") from None
        raise ConflictError("name already exists") from None


class _RealmRepo:
    T = "auth_realms"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(
        self, type: str, name: str, config: dict[str, Any] | None = None, enabled: bool = True, order: int | None = None
    ) -> AuthRealm:
        cfg = check_realm_input(type, name, config or {}, self.s.tenant_id)
        with _conflicts(), self.s.write() as conn:
            if order is None:
                order = conn.execute(
                    text(f'SELECT coalesce(max("order"), -1) + 1 FROM {self.T} WHERE tenant_id = :t'),
                    {"t": self.s.tenant_id},
                ).scalar_one()
            realm = AuthRealm(
                id=_new_id(),
                tenant_id=self.s.tenant_id,
                created_at=_now(),
                type=type,
                name=name,
                order=order,
                enabled=enabled,
                config=cfg,
            )
            self.s.insert(conn, self.T, realm.model_dump())
            self.s.audit(conn, "auth_realm.created", "auth_realm", realm.id, {"type": type, "name": name})
        return realm

    def get(self, realm_id: str) -> AuthRealm | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, realm_id, AuthRealm)

    def list(self) -> list[AuthRealm]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, AuthRealm, order=REALM_ORDER)

    def update(self, realm_id: str, **fields: Any) -> AuthRealm | None:
        if not fields.keys() <= REALM_UPDATABLE:
            raise ValueError("unknown realm field")
        changes = dict(fields)
        if "config" in changes:
            changes["config"] = check_config(changes["config"], self.s.tenant_id)
        if "name" in changes and (not isinstance(changes["name"], str) or not changes["name"].strip()):
            raise ValueError("realm name must not be blank")
        with _conflicts(), self.s.write() as conn:
            realm = self.s.get(conn, self.T, realm_id, AuthRealm)
            if realm is None:
                return None
            AuthRealm.model_validate({**realm.model_dump(), **changes})
            updated = self.s.update(conn, self.T, realm.id, {**changes, "updated_at": _now()}, AuthRealm)
            self.s.audit(conn, "auth_realm.updated", "auth_realm", realm.id, {"fields": sorted(fields)})
            return updated

    def delete(self, realm_id: str) -> bool:
        with self.s.write() as conn:
            realm = self.s.get(conn, self.T, realm_id, AuthRealm)
            if realm is None:
                return False
            conn.execute(
                text(f"DELETE FROM {self.T} WHERE id = :id AND tenant_id = :t"), {"id": realm.id, "t": self.s.tenant_id}
            )
            self.s.audit(conn, "auth_realm.deleted", "auth_realm", realm.id, {"type": realm.type, "name": realm.name})
            return True

    def reorder(self, ids: list[str]) -> bool:
        with self.s.write() as conn:
            mine = [r.id for r in self.s.list(conn, self.T, AuthRealm, order=REALM_ORDER)]
            wanted = [_uid(i) for i in ids]
            if len(set(wanted)) != len(wanted) or any(i is None or i not in mine for i in wanted):
                return False
            for position, realm_id in enumerate([*wanted, *[i for i in mine if i not in wanted]]):
                conn.execute(
                    text(f'UPDATE {self.T} SET "order" = :o, updated_at = :n WHERE id = :id AND tenant_id = :t'),
                    {"o": position, "n": _now(), "id": realm_id, "t": self.s.tenant_id},
                )
            self.s.audit(conn, "auth_realm.reordered", "auth_realm", "order", {"count": len(ids)})
            return True


class _RoleMappingRepo:
    T = "role_mappings"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, roles: list[str], rules: dict[str, Any], enabled: bool = True) -> RoleMapping:
        if not isinstance(name, str) or not name.strip() or not isinstance(rules, dict):
            raise ValueError("a mapping needs a name and rules object")
        checked = check_roles(roles)
        mapping = RoleMapping(
            id=_new_id(),
            tenant_id=self.s.tenant_id,
            created_at=_now(),
            name=name,
            enabled=enabled,
            roles=checked,
            rules=rules,
        )
        with _conflicts(), self.s.write() as conn:
            self.s.insert(conn, self.T, mapping.model_dump())
            self.s.audit(conn, "role_mapping.created", "role_mapping", mapping.id, {"name": name, "roles": checked})
        return mapping

    def get(self, mapping_id: str) -> RoleMapping | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, mapping_id, RoleMapping)

    def list(self) -> list[RoleMapping]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, RoleMapping)

    def update(self, mapping_id: str, **fields: Any) -> RoleMapping | None:
        if not fields.keys() <= MAPPING_UPDATABLE:
            raise ValueError("unknown role mapping field")
        changes = dict(fields)
        if "roles" in changes:
            changes["roles"] = check_roles(changes["roles"])
        if "rules" in changes and not isinstance(changes["rules"], dict):
            raise ValueError("rules must be an object")
        with _conflicts(), self.s.write() as conn:
            mapping = self.s.get(conn, self.T, mapping_id, RoleMapping)
            if mapping is None:
                return None
            RoleMapping.model_validate({**mapping.model_dump(), **changes})
            updated = self.s.update(conn, self.T, mapping.id, {**changes, "updated_at": _now()}, RoleMapping)
            self.s.audit(conn, "role_mapping.updated", "role_mapping", mapping.id, {"fields": sorted(fields)})
            return updated

    def delete(self, mapping_id: str) -> bool:
        with self.s.write() as conn:
            mapping = self.s.get(conn, self.T, mapping_id, RoleMapping)
            if mapping is None:
                return False
            conn.execute(
                text(f"DELETE FROM {self.T} WHERE id = :id AND tenant_id = :t"),
                {"id": mapping.id, "t": self.s.tenant_id},
            )
            self.s.audit(conn, "role_mapping.deleted", "role_mapping", mapping.id, {"name": mapping.name})
            return True


class _LocalUserRepo:
    T = "local_users"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, username: str, email: str, password_hash: str, must_change_password: bool = False,
               password_expires_at: datetime | None = None, status: str = "active") -> LocalUser:
        if not isinstance(username, str) or not username.strip() or not password_hash:
            raise ValueError("a local user needs a username and a password hash")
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
        with _conflicts(), self.s.write() as conn:
            self.s.insert(conn, self.T, user.model_dump())
            self.s.audit(conn, "local_user.created", "local_user", user.id, {"username": username})
        return user

    def get(self, user_id: str) -> LocalUser | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, user_id, LocalUser)

    def get_by_username(self, username: str) -> LocalUser | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, LocalUser, "lower(username) = lower(:u)", {"u": str(username)})
            return rows[0] if rows else None

    def list(self) -> list[LocalUser]:
        with self.s.read() as conn:
            return self.s.list(conn, self.T, LocalUser)

    def _change(
        self,
        user_id: str,
        action: str,
        changes: dict[str, Any],
        metadata: dict[str, Any] | None = None,
        increment_failures: bool = False,
    ) -> LocalUser | None:
        with self.s.write() as conn:
            user = self.s.get(conn, self.T, user_id, LocalUser)
            if user is None:
                return None
            if increment_failures:
                changes = {**changes, "failed_attempts": user.failed_attempts + 1}
                metadata = {"failed_attempts": user.failed_attempts + 1}
            updated = self.s.update(conn, self.T, user.id, {**changes, "updated_at": _now()}, LocalUser)
            self.s.audit(conn, action, "local_user", user.id, metadata)
            return updated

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
        return self._change(user_id, "local_user.login_failed", {}, increment_failures=True)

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
            {"mfa": mfa.model_dump(mode="json")},
            {"totp_enrolled": totp_enrolled, "recovery_codes": len(recovery_hashes)},
        )

    def set_status(self, user_id: str, status: str) -> LocalUser | None:
        if status not in ("active", "disabled", "pending_delivery"):
            raise ValueError("status must be active, disabled or pending_delivery")
        return self._change(user_id, "local_user.status_changed", {"status": status}, {"status": status})

    def consume_recovery_code(self, user_id: str, code_hash: str) -> bool:
        rid = _uid(user_id)
        if rid is None:
            return False
        with self.s.write() as conn:
            # the row lock makes the read-check-remove one step: a concurrent use of the same code waits, then misses
            conn.execute(text(f"SELECT id FROM {self.T} WHERE id = :id AND tenant_id = :t FOR UPDATE"),
                         {"id": rid, "t": self.s.tenant_id})
            user = self.s.get(conn, self.T, rid, LocalUser)
            remaining = _without(user.mfa.recovery_hashes, code_hash) if user is not None else None
            if user is None or remaining is None:
                return False
            mfa = user.mfa.model_copy(update={"recovery_hashes": remaining})
            self.s.update(conn, self.T, user.id, {"mfa": mfa.model_dump(mode="json"), "updated_at": _now()}, LocalUser)
            self.s.audit(conn, "local_user.mfa_changed", "local_user", user.id,
                         {"totp_enrolled": mfa.totp_enrolled, "recovery_codes": len(remaining)})
            return True


class _SessionRepo:
    T = "auth_sessions"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create_family(self, user_id: str, realm_id: str, token_hash: str, expires_at: datetime,
                      mfa_verified: bool = False, signing_kid: str | None = None) -> AuthSession:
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
        with self.s.write() as conn:
            self.s.insert(conn, self.T, session.model_dump())
            self.s.audit(conn, "auth_session.created", "auth_session", sid, {"user_id": user_id, "realm_id": realm_id})
        return session

    def get(self, family_id: str) -> AuthSession | None:
        with self.s.read() as conn:
            return self.s.get(conn, self.T, family_id, AuthSession)

    def get_by_hash(self, token_hash: str) -> AuthSession | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, self.T, AuthSession, "current_token_hash = :h", {"h": token_hash})
            return rows[0] if rows else None

    def rotate(self, presented_hash: str, new_hash: str) -> tuple[str, AuthSession | None]:
        """Rotation is routine bookkeeping and appends no audit event. A reuse revokes the family and does."""
        with self.s.write() as conn:
            live = self.s.list(
                conn,
                self.T,
                AuthSession,
                "status = 'active' AND expires_at > :now AND (current_token_hash = :h "
                "OR previous_hashes @> CAST(:hj AS jsonb))",
                {"now": _now(), "h": presented_hash, "hj": json.dumps([presented_hash])},
            )
            hit = next((x for x in live if x.current_token_hash == presented_hash), None)
            if hit is not None:
                previous = [*hit.previous_hashes, hit.current_token_hash][-PREVIOUS_HASH_LIMIT:]
                updated = self.s.update(
                    conn,
                    self.T,
                    hit.id,
                    {"current_token_hash": new_hash, "previous_hashes": previous, "updated_at": _now()},
                    AuthSession,
                )
                return "ok", updated
            if not live:
                return "unknown", None
            stale = live[0]
            revoked = self.s.update(
                conn,
                self.T,
                stale.id,
                {"status": "revoked", "revoked_reason": "reuse", "updated_at": _now()},
                AuthSession,
            )
            self.s.audit(conn, "auth_session.reuse_detected", "auth_session", stale.id, {"user_id": stale.user_id})
            return "reuse", revoked

    def set_meta(self, family_id: str, mfa_verified: bool | None = None,
                 signing_kid: str | None = None) -> AuthSession | None:
        changes: dict[str, Any] = {}
        if mfa_verified is not None:
            changes["mfa_verified"] = mfa_verified
        if signing_kid is not None:
            changes["signing_kid"] = signing_kid
        if not changes:
            return None
        with self.s.write() as conn:
            session = self.s.get(conn, self.T, family_id, AuthSession)
            if session is None or session.status != "active":
                return None
            return self.s.update(conn, self.T, session.id, {**changes, "updated_at": _now()}, AuthSession)

    def revoke_family(self, family_id: str, reason: str = "logout") -> bool:
        with self.s.write() as conn:
            session = self.s.get(conn, self.T, family_id, AuthSession)
            if session is None:
                return False
            if session.status == "active":
                self.s.update(
                    conn,
                    self.T,
                    session.id,
                    {"status": "revoked", "revoked_reason": reason, "updated_at": _now()},
                    AuthSession,
                )
                self.s.audit(conn, "auth_session.revoked", "auth_session", session.id, {"reason": reason})
            return True

    def revoke_user(self, user_id: str, reason: str = "password_changed", except_id: str | None = None) -> int:
        with self.s.write() as conn:
            count = conn.execute(
                text(
                    f"UPDATE {self.T} SET status = 'revoked', revoked_reason = :r, updated_at = :n "
                    "WHERE tenant_id = :t AND user_id = :u AND status = 'active' AND id IS DISTINCT FROM :x"
                ),
                {"r": reason, "n": _now(), "t": self.s.tenant_id, "u": user_id, "x": except_id},
            ).rowcount
            if count:
                self.s.audit(
                    conn, "auth_session.user_revoked", "local_user", user_id, {"reason": reason, "sessions": count}
                )
            return count


class _PlatformRealmRepo:
    """Cross-tenant realm access through the platform role. Platform realms have no tenant audit chain."""

    T = "auth_realms"

    def __init__(self, repo: PostgresRepository) -> None:
        self.r = repo

    def find_by_binding(self, issuer: str, audience: str) -> AuthRealm | None:
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(
                text(
                    f"SELECT * FROM {self.T} WHERE type IN ('oidc', 'jwt') AND lower(config->>'issuer') = lower(:i) "
                    "AND config->>'audience' = :a ORDER BY created_at, id LIMIT 1"
                ),
                {"i": str(issuer), "a": audience},
            ).first()
            return _build(AuthRealm, row) if row is not None else None

    def list_for_tenant(self, tenant_id: str) -> list[AuthRealm]:
        tid = _uid(tenant_id)
        if tid is None:
            return []
        with self.r._session(self.r.platform_role) as conn:
            rows = conn.execute(
                text(f"SELECT * FROM {self.T} WHERE tenant_id = :t ORDER BY {REALM_ORDER}"), {"t": tid}
            ).all()
            return [_build(AuthRealm, r) for r in rows]

    def list_platform(self) -> list[AuthRealm]:
        with self.r._session(self.r.platform_role) as conn:
            rows = conn.execute(text(f"SELECT * FROM {self.T} WHERE tenant_id IS NULL ORDER BY {REALM_ORDER}")).all()
            return [_build(AuthRealm, r) for r in rows]

    def create_platform(
        self, type: str, name: str, config: dict[str, Any] | None = None, enabled: bool = True, order: int | None = None
    ) -> AuthRealm:
        from dpe_store.postgres import _insert

        cfg = check_realm_input(type, name, config or {}, PLATFORM_SECRET_SCOPE)
        with _conflicts(), self.r._session(self.r.platform_role) as conn:
            if order is None:
                order = conn.execute(
                    text(f'SELECT coalesce(max("order"), -1) + 1 FROM {self.T} ' "WHERE tenant_id IS NULL")
                ).scalar_one()
            realm = AuthRealm(
                id=_new_id(),
                tenant_id=None,
                created_at=_now(),
                type=type,
                name=name,
                order=order,
                enabled=enabled,
                config=cfg,
            )
            _insert(conn, self.T, realm.model_dump())
        return realm


class _SigningKeyRepo:
    T = "auth_signing_keys"

    def __init__(self, repo: PostgresRepository) -> None:
        self.r = repo

    def create(
        self, kid: str, secret_ref: SecretRef, not_before: datetime, retire_after: datetime | None = None
    ) -> SigningKey:
        from dpe_store.postgres import _insert

        check_ref_scope(secret_ref, PLATFORM_SECRET_SCOPE)
        key = SigningKey(
            id=_new_id(),
            created_at=_now(),
            kid=kid,
            secret_ref=secret_ref,
            not_before=not_before,
            retire_after=retire_after,
        )
        with _conflicts(), self.r._session(self.r.platform_role) as conn:
            _insert(conn, self.T, {**key.model_dump(), "secret_ref": secret_ref.model_dump(mode="json")})
        return key

    def get_by_kid(self, kid: str) -> SigningKey | None:
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text(f"SELECT * FROM {self.T} WHERE kid = :k"), {"k": kid}).first()
            return _build(SigningKey, row) if row is not None else None

    def list(self) -> list[SigningKey]:
        with self.r._session(self.r.platform_role) as conn:
            return [
                _build(SigningKey, r)
                for r in conn.execute(text(f"SELECT * FROM {self.T} ORDER BY created_at, id")).all()
            ]

    def set_status(self, kid: str, status: str, retire_after: datetime | None = None) -> SigningKey | None:
        if status not in ("active", "retiring", "retired"):
            raise ValueError("status must be active, retiring or retired")
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(
                text(
                    f"UPDATE {self.T} SET status = :s, retire_after = coalesce(:ra, retire_after) "
                    "WHERE kid = :k RETURNING *"
                ),
                {"s": status, "ra": retire_after, "k": kid},
            ).first()
            return _build(SigningKey, row) if row is not None else None
