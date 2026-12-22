"""Snowflake connector: one dedicated role per access request, scope-limited, never OWNERSHIP or admin grants."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ConfigDict, model_validator

from dpe_connectors.models import (
    CONTRACT_VERSION,
    AccessGrant,
    AccessMode,
    AccessRequest,
    AuthMethod,
    ConnectorCapabilities,
    ConnectorCheck,
    ConnectorError,
    ConnectorUnavailable,
    GrantPlan,
    GrantResult,
    HealthState,
    HealthStatus,
    PlannedPrivilege,
    ScopeType,
    SecretResolver,
    SecretValue,
    UsageEvent,
)
from dpe_store.models import SecretRef

PLATFORM_ID = "snowflake"
PRIVATE_LINK_SUFFIX = ".privatelink.snowflakecomputing.com"

READ_PRIVILEGES = ("SELECT",)
WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE")
# Nothing outside this set can be planned. Forbidden privileges are listed to fail loudly if ever added above.
ALLOWED_PRIVILEGES = frozenset({"USAGE", *READ_PRIVILEGES, *WRITE_PRIVILEGES})
FORBIDDEN_PRIVILEGES = frozenset({"OWNERSHIP", "ACCOUNTADMIN", "MANAGE GRANTS", "ALL", "ALL PRIVILEGES"})
_MAX_IDENT = 255


class SnowflakeClient(Protocol):
    def execute(self, sql: str) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


class PrivateLinkConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    host: str | None = None  # <account>.<region>.privatelink.snowflakecomputing.com

    @model_validator(mode="after")
    def _check(self) -> "PrivateLinkConfig":
        if self.enabled and not (self.host and self.host.lower().endswith(PRIVATE_LINK_SUFFIX)):
            raise ValueError(f"private link host must end with {PRIVATE_LINK_SUFFIX}")
        return self


class SnowflakeConfig(BaseModel):
    """Non-secret connection settings. The key or token itself arrives through a SecretRef."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account: str
    admin_user: str
    auth_method: AuthMethod = AuthMethod.key_pair
    warehouse: str | None = None
    private_link: PrivateLinkConfig = PrivateLinkConfig()


ClientFactory = Callable[[SnowflakeConfig, SecretValue], SnowflakeClient]
MonitorClientProvider = Callable[[AccessGrant], SnowflakeClient]


def quote_ident(name: str) -> str:
    if not name or len(name) > _MAX_IDENT or any(ord(ch) < 32 for ch in name):
        raise ConnectorError("invalid_request", "invalid identifier")
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    if any(ord(ch) < 32 for ch in value):
        raise ConnectorError("invalid_request", "invalid string literal")
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def role_name(tenant_id: str, request_id: str) -> str:
    return f"DPE_{tenant_id}_{request_id}"


def _object_sql(object_type: str, path: tuple[str, ...]) -> str:
    return f"{object_type} " + ".".join(quote_ident(p) for p in path)


def _privileges_for(mode: AccessMode, scope: Any) -> list[PlannedPrivilege]:
    data_privs = READ_PRIVILEGES + (WRITE_PRIVILEGES if mode == AccessMode.write else ())
    out: list[PlannedPrivilege] = []

    def add(priv: str, object_type: str, path: tuple[str, ...]) -> None:
        item = PlannedPrivilege(privilege=priv, object_type=object_type, path=path)
        if priv not in ALLOWED_PRIVILEGES or priv in FORBIDDEN_PRIVILEGES:
            raise ConnectorError("invalid_request", f"privilege not allowed: {priv}")
        if item not in out:
            out.append(item)

    for db in scope.databases:
        add("USAGE", "DATABASE", (db,))
        add("USAGE", "ALL SCHEMAS IN DATABASE", (db,))
        for p in data_privs:
            add(p, "ALL TABLES IN DATABASE", (db,))
    for db, schema in scope.schemas:
        add("USAGE", "DATABASE", (db,))
        add("USAGE", "SCHEMA", (db, schema))
        for p in data_privs:
            add(p, "ALL TABLES IN SCHEMA", (db, schema))
    for db, schema, table in scope.tables:
        add("USAGE", "DATABASE", (db,))
        add("USAGE", "SCHEMA", (db, schema))
        for p in data_privs:
            add(p, "TABLE", (db, schema, table))
    for wh in scope.warehouses:
        add("USAGE", "WAREHOUSE", (wh,))
    return out


def _grant_sql(priv: PlannedPrivilege, role: str) -> str:
    return f"GRANT {priv.privilege} ON {_object_sql(priv.object_type, priv.path)} TO ROLE {quote_ident(role)}"


def _revoke_sql(priv: PlannedPrivilege, role: str) -> str:
    return f"REVOKE {priv.privilege} ON {_object_sql(priv.object_type, priv.path)} FROM ROLE {quote_ident(role)}"


class SnowflakeConnector:
    platform_id = PLATFORM_ID
    contract_version = CONTRACT_VERSION

    def __init__(
        self,
        config: SnowflakeConfig,
        client_factory: ClientFactory,
        monitor_client_provider: MonitorClientProvider | None = None,
    ) -> None:
        self._config = config
        self._client_factory = client_factory
        self._monitor = monitor_client_provider

    def capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            access_modes=(AccessMode.read, AccessMode.write),
            scope_types=(ScopeType.database, ScopeType.schema_, ScopeType.table, ScopeType.warehouse),
            auth_methods=(AuthMethod.key_pair, AuthMethod.oauth),
        )

    # -- planning (pure) ---------------------------------------------------------------------------------------------

    def plan_grant(self, req: AccessRequest) -> GrantPlan:
        if req.platform_id != PLATFORM_ID:
            raise ConnectorError("invalid_request", "request is not for snowflake")
        role = role_name(req.tenant_id, req.request_id)
        privileges = _privileges_for(req.mode, req.scope)
        comment = f"DPE tenant={req.tenant_id} request={req.request_id} expires={_iso(req.expires_at)}"
        statements = [f"CREATE ROLE IF NOT EXISTS {quote_ident(role)} COMMENT = {quote_literal(comment)}"]
        statements += [_grant_sql(p, role) for p in privileges]
        if req.principal:
            statements.append(f"GRANT ROLE {quote_ident(role)} TO USER {quote_ident(req.principal)}")
        return GrantPlan(
            tenant_id=req.tenant_id,
            request_id=req.request_id,
            platform_id=PLATFORM_ID,
            mode=req.mode,
            role_name=role,
            expires_at=req.expires_at,
            principal=req.principal,
            scope=req.scope,
            privileges=tuple(privileges),
            statements=tuple(statements),
        )

    # -- execution ---------------------------------------------------------------------------------------------------

    def _open(self, admin_ref: SecretRef, resolver: SecretResolver, tenant_id: str) -> SnowflakeClient:
        if admin_ref.scope != tenant_id:
            raise ConnectorUnavailable("admin credential is not scoped to this tenant")
        try:
            secret = resolver.resolve(admin_ref)
            return self._client_factory(self._config, secret)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - never echo the underlying message, it may carry secret material
            raise ConnectorUnavailable(f"admin credential unusable ({type(exc).__name__})") from None

    def verify(self, admin_ref: SecretRef, resolver: SecretResolver) -> ConnectorCheck:
        client = self._open(admin_ref, resolver, admin_ref.scope)
        try:
            rows = client.execute("SELECT CURRENT_ROLE() AS ROLE")
        except Exception as exc:  # noqa: BLE001
            raise ConnectorUnavailable(f"verification query failed ({type(exc).__name__})") from None
        finally:
            client.close()
        current = str(next(iter(rows[0].values()), "")) if rows else ""
        if current.upper() == "ACCOUNTADMIN":
            return ConnectorCheck(ok=False, detail="admin credential uses ACCOUNTADMIN, use a narrower role")
        return ConnectorCheck(ok=True, detail=f"connected with role {current}")

    def apply_grant(self, plan: GrantPlan, admin_ref: SecretRef, resolver: SecretResolver) -> GrantResult:
        if plan.role_name != role_name(plan.tenant_id, plan.request_id):
            raise ConnectorError("invalid_request", "plan role does not match tenant and request")
        client = self._open(admin_ref, resolver, plan.tenant_id)
        grant = AccessGrant(
            tenant_id=plan.tenant_id,
            request_id=plan.request_id,
            platform_id=PLATFORM_ID,
            mode=plan.mode,
            scope=plan.scope,
            role_name=plan.role_name,
            expires_at=plan.expires_at,
            principal=plan.principal,
        )
        try:
            for sql in plan.statements:
                client.execute(sql)
        except Exception as exc:  # noqa: BLE001
            self._cleanup(client, grant)
            raise ConnectorError("grant_failed", f"statement failed ({type(exc).__name__})") from None
        finally:
            client.close()
        return GrantResult(grant=grant, statements=plan.statements, applied_at=datetime.now(timezone.utc))

    @staticmethod
    def _cleanup(client: SnowflakeClient, grant: AccessGrant) -> None:
        try:
            client.execute(f"DROP ROLE IF EXISTS {quote_ident(grant.role_name)}")
        except Exception:  # noqa: BLE001 - best effort, the caller already has a failure to report
            pass

    def revoke_grant(self, grant: AccessGrant, admin_ref: SecretRef, resolver: SecretResolver) -> None:
        if grant.role_name != role_name(grant.tenant_id, grant.request_id):
            raise ConnectorError("invalid_request", "grant role does not match tenant and request")
        client = self._open(admin_ref, resolver, grant.tenant_id)
        role = grant.role_name
        try:
            exists = client.execute(f"SHOW ROLES LIKE {quote_literal(role)}")
            if exists:
                if grant.principal:
                    client.execute(f"REVOKE ROLE {quote_ident(role)} FROM USER {quote_ident(grant.principal)}")
                for priv in _privileges_for(grant.mode, grant.scope):
                    client.execute(_revoke_sql(priv, role))
            client.execute(f"DROP ROLE IF EXISTS {quote_ident(role)}")
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("revoke_failed", f"statement failed ({type(exc).__name__})") from None
        finally:
            client.close()

    # -- monitoring --------------------------------------------------------------------------------------------------

    def health(self, grant: AccessGrant) -> HealthStatus:
        if self._monitor is None:
            return HealthStatus(state=HealthState.unavailable, detail="no monitoring client configured")
        try:
            client = self._monitor(grant)
            try:
                rows = client.execute(f"SHOW ROLES LIKE {quote_literal(grant.role_name)}")
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            return HealthStatus(state=HealthState.unavailable, detail=f"platform unreachable ({type(exc).__name__})")
        if not rows:
            return HealthStatus(state=HealthState.degraded, detail="role not found")
        return HealthStatus(state=HealthState.healthy)

    def usage_telemetry(self, grant: AccessGrant, since: datetime) -> list[UsageEvent]:
        if self._monitor is None:
            raise ConnectorUnavailable("no monitoring client configured")
        sql = (
            "SELECT QUERY_ID, USER_NAME, QUERY_TYPE, START_TIME, TOTAL_ELAPSED_TIME, EXECUTION_STATUS "
            "FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY "
            f"WHERE ROLE_NAME = {quote_literal(grant.role_name)} "
            f"AND START_TIME >= {quote_literal(_iso(since))}::TIMESTAMP_LTZ ORDER BY START_TIME"
        )
        client = self._monitor(grant)
        try:
            rows = client.execute(sql)
        finally:
            client.close()
        events = []
        for row in rows:
            events.append(
                UsageEvent(
                    tenant_id=grant.tenant_id,
                    platform_id=PLATFORM_ID,
                    role_name=grant.role_name,
                    event_id=str(row["QUERY_ID"]),
                    occurred_at=row["START_TIME"],
                    user_name=str(row.get("USER_NAME", "")),
                    action=str(row.get("QUERY_TYPE", "")),
                    status=str(row.get("EXECUTION_STATUS", "")),
                    duration_ms=int(row.get("TOTAL_ELAPSED_TIME", 0) or 0),
                )
            )
        return events


def _iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
