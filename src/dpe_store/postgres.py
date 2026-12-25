"""PostgreSQL implementation of the repository contract (docs/contracts/repository.md).

Every operation runs in one transaction that first switches to a restricted database role and sets
``app.tenant_id`` with ``SET LOCAL`` semantics, so row-level security is a second layer under the explicit
``tenant_id`` filters in each query. Writes also take a per-tenant advisory lock, which serializes the audit hash
chain, blueprint version numbers and quota upserts of one tenant.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, TypeVar
from uuid import UUID, uuid4

from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from dpe.secrets import redact_sensitive_mapping, shape_scrubber
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store.audit_chain import GENESIS_HASH, compute_hash, first_broken_link
from dpe_store.memory import CHANGE_REQUEST_UPDATABLE, PROFILE_FIELDS, TenantSuspendedError
from dpe_store.models import (
    RUN_TRANSITIONS,
    TERMINAL_CHANGE_REQUEST_STATES,
    TERMINAL_RUN_STATUSES,
    AgentTaskRecord,
    Approval,
    ApprovalDecision,
    ApprovalType,
    AuditEvent,
    Blueprint,
    ChangeRequestKind,
    ChangeRequestRecord,
    ChangeRequestState,
    Connection,
    ConnectionStatus,
    DeploymentRun,
    DriftFindingRecord,
    Environment,
    EnvironmentType,
    EvidenceBundleRecord,
    FreezeRecord,
    GovernanceProfileRecord,
    ImplementationPackageRecord,
    IntegrationRecord,
    Incident,
    IncidentState,
    Membership,
    Project,
    PromotionPathRecord,
    Quota,
    RunAction,
    ReviewTask,
    RunLogRecord,
    RunStatus,
    SecretRef,
    StateBackendRecord,
    StateBackendStatus,
    StateBackendStrategy,
    Tenant,
    TenantAccount,
    UsageRecord,
    User,
    Workspace,
)
from dpe_store.postgres_sre import _SreRepo
from dpe_store.postgres_auth import (
    _LocalUserRepo,
    _PlatformRealmRepo,
    _RealmRepo,
    _RoleMappingRepo,
    _SessionRepo,
    _SigningKeyRepo,
)
from dpe_store.postgres_ext import (
    _AccessGrantRepo,
    _AccessNoticeRepo,
    _AccessRequestRepo,
    _ConnectorIntegrationRepo,
    _ConnectorPluginRepo,
    _DataObsRegistrationRepo,
    _NotificationChannelRepo,
    _PlatformDataObsRegistrations,
    _PlatformResourceRepo,
    _RemediationRepo,
    _TriageRepo,
    _WebhookThrottleRepo,
)
from dpe_store.protocol import (
    ConflictError,
    ImmutableRecordError,
    InvalidTransitionError,
    QuotaExceededError,
    StoreError,
    UnknownTenantError,
)

T = TypeVar("T")
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*\Z")
_JSON_COLUMNS = frozenset({"settings", "labels", "components", "constraints", "outputs", "secret_ref", "metadata",
                           "input", "output", "scope", "policy_results", "plan_preview", "approvals", "granted_scope",
                           "statements", "manifest", "config", "events", "blueprint_diff", "admin_ref", "fields",
                           "allowed_windows", "ordered_environment_ids", "environment_ids", "details", "content",
                           "cause_kinds", "actions", "pending_decisions", "roles", "rules", "mfa",
                           "previous_hashes", "body"})
# Column names that are jsonb only in some tables. ``summary`` is jsonb in drift_findings but text in remediations.
_TABLE_JSON_COLUMNS: dict[str, frozenset[str]] = {"drift_findings": frozenset({"summary"})}


def _is_json(table: str, key: str) -> bool:
    return key in _JSON_COLUMNS or key in _TABLE_JSON_COLUMNS.get(table, frozenset())


def normalize_url(url: str) -> str:
    """Select the pg8000 driver for plain ``postgresql://`` and ``postgres://`` URLs."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+pg8000://" + url[len(prefix):]
    return url


def _sqlstate(exc: DBAPIError) -> tuple[str | None, str | None]:
    """Return ``(SQLSTATE, constraint name)`` of a driver error. pg8000 puts an error-field dict in ``args[0]``."""
    fields = exc.orig.args[0] if exc.orig is not None and exc.orig.args else None
    if isinstance(fields, dict):
        return fields.get("C"), fields.get("n")
    return None, None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


def _uid(value: str | None) -> str | None:
    """Return the canonical UUID string, or ``None`` when the id cannot exist (treated as a missing record)."""
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError):
        return None


def _convert(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    return value


def _build(cls: type[T], row: Any) -> T:
    return cls(**{k: _convert(v) for k, v in row._mapping.items()})  # type: ignore[call-arg]


def _values(table: str, values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, Enum):
            value = value.value
        if _is_json(table, key) and value is not None:
            value = json.dumps(value, default=str)
        out[key] = value
    return out


def _placeholder(table: str, key: str) -> str:
    return f"CAST(:{key} AS jsonb)" if _is_json(table, key) else f":{key}"


def _insert(conn: SAConnection, table: str, values: dict[str, Any]) -> None:
    cols = ", ".join(f'"{k}"' for k in values)
    marks = ", ".join(_placeholder(table, k) for k in values)
    conn.execute(text(f"INSERT INTO {table} ({cols}) VALUES ({marks})"), _values(table, values))


def _update(conn: SAConnection, table: str, record_id: str, tenant_id: str, changes: dict[str, Any], cls: type[T]) -> T:
    sets = ", ".join(f'"{k}" = {_placeholder(table, k)}' for k in changes)
    params = {**_values(table, changes), "_id": record_id, "_t": tenant_id}
    row = conn.execute(text(f"UPDATE {table} SET {sets} WHERE id = :_id AND tenant_id = :_t RETURNING *"), params)
    return _build(cls, row.one())


class PostgresRepository:
    """``Repository`` backed by PostgreSQL. ``url`` is a SQLAlchemy URL (never logged). A plain ``postgresql://``
    URL selects the pg8000 driver."""

    def __init__(self, url: str, *, app_role: str | None = "dpe_app", platform_role: str | None = "dpe_platform",
                 engine: Engine | None = None) -> None:
        for role in (app_role, platform_role):
            if role is not None and not _IDENT.match(role):
                raise ValueError("invalid role name")
        self.engine = engine or create_engine(normalize_url(url), pool_pre_ping=True)
        self.app_role = app_role
        self.platform_role = platform_role
        self.platform = PostgresPlatformRepository(self)

    def for_tenant(self, ctx: TenantContext) -> PostgresTenantRepository:
        return PostgresTenantRepository(self, ctx)

    def dispose(self) -> None:
        self.engine.dispose()

    @contextmanager
    def _session(self, role: str | None, tenant_id: str | None = None) -> Iterator[SAConnection]:
        try:
            with self.engine.begin() as conn:
                if role is not None:
                    conn.execute(text(f'SET LOCAL ROLE "{role}"'))
                if tenant_id is not None:
                    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
                yield conn
        except DBAPIError as exc:
            state, constraint = _sqlstate(exc)
            if state == "23503" and constraint is not None and constraint.endswith("_tenant_id_fkey"):
                raise UnknownTenantError("unknown tenant") from None
            raise


class _Scope:
    """Tenant-bound helper. Every tenant query goes through here with the context's tenant id."""

    def __init__(self, repo: PostgresRepository, ctx: TenantContext) -> None:
        self.repo = repo
        self.ctx = ctx

    @property
    def tenant_id(self) -> str:
        return self.ctx.tenant_id

    @contextmanager
    def read(self) -> Iterator[SAConnection]:
        with self.repo._session(self.repo.app_role, self.tenant_id) as conn:
            yield conn

    @contextmanager
    def write(self) -> Iterator[SAConnection]:
        with self.repo._session(self.repo.app_role, self.tenant_id) as conn:
            self.lock(conn)
            if self.ctx.is_suspended or self._status(conn) == TenantStatus.suspended.value:
                raise TenantSuspendedError("tenant_suspended")
            yield conn

    def enforce_quota(self, conn: SAConnection, name: str, table: str, where: str = "",
                      params: dict[str, Any] | None = None) -> None:
        """Raise QuotaExceededError when the tenant's rows in ``table`` reached its quota. Caller holds the lock."""
        limit = conn.execute(text('SELECT "limit" FROM quotas WHERE tenant_id = :t AND name = :n'),
                             {"t": self.tenant_id, "n": name}).scalar()
        if limit is None:
            return
        clause = f" AND {where}" if where else ""
        used = conn.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t{clause}"),
                            {"t": self.tenant_id, **(params or {})}).scalar_one()
        if used >= limit:
            raise QuotaExceededError(name, limit)

    def lock(self, conn: SAConnection) -> None:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:t, 0))"), {"t": self.tenant_id})

    def _status(self, conn: SAConnection) -> str | None:
        return conn.execute(text("SELECT status FROM tenants WHERE id = :t"), {"t": self.tenant_id}).scalar()

    def get(self, conn: SAConnection, table: str, record_id: str, cls: type[T]) -> T | None:
        rid = _uid(record_id)
        if rid is None:
            return None
        row = conn.execute(text(f"SELECT * FROM {table} WHERE id = :id AND tenant_id = :t"),
                           {"id": rid, "t": self.tenant_id}).first()
        return _build(cls, row) if row is not None else None

    def list(self, conn: SAConnection, table: str, cls: type[T], where: str = "", params: dict[str, Any] | None = None,
             order: str = "created_at, id") -> list[T]:
        clause = f" AND {where}" if where else ""
        rows = conn.execute(text(f"SELECT * FROM {table} WHERE tenant_id = :t{clause} ORDER BY {order}"),
                            {"t": self.tenant_id, **(params or {})}).all()
        return [_build(cls, r) for r in rows]

    def insert(self, conn: SAConnection, table: str, values: dict[str, Any]) -> None:
        _insert(conn, table, {"tenant_id": self.tenant_id, **values})

    def update(self, conn: SAConnection, table: str, record_id: str, changes: dict[str, Any], cls: type[T]) -> T:
        return _update(conn, table, record_id, self.tenant_id, changes, cls)

    def audit(self, conn: SAConnection, action: str, resource_type: str, resource_id: str,
              metadata: dict[str, Any] | None = None) -> AuditEvent:
        """Append to the tenant's hash chain. The caller holds the tenant advisory lock."""
        last = conn.execute(text("SELECT seq, hash FROM audit_events WHERE tenant_id = :t ORDER BY seq DESC LIMIT 1"),
                            {"t": self.tenant_id}).first()
        prev_hash = last.hash if last else GENESIS_HASH
        fields: dict[str, Any] = {
            "id": _new_id(),
            "tenant_id": self.tenant_id,
            "seq": (last.seq if last else 0) + 1,
            "created_at": _now(),
            "actor_type": self.ctx.actor_type,
            "actor_id": self.ctx.user_id,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "metadata": shape_scrubber().scrub(metadata or {}),
        }
        draft = AuditEvent(**fields, prev_hash=prev_hash, hash=GENESIS_HASH)
        event = draft.model_copy(update={"hash": compute_hash(prev_hash, draft.model_dump(mode="json"))})
        _insert(conn, "audit_events", {**event.model_dump(), "actor_type": event.actor_type.value})
        return event


class _WorkspaceRepo:
    UPDATABLE = frozenset({"name", "description"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, description: str = "", owner: str | None = None) -> Workspace:
        ws = Workspace(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), name=name,
                       description=description, owner=owner)
        with self.s.write() as conn:
            self.s.insert(conn, "workspaces", ws.model_dump())
            self.s.audit(conn, "workspace.created", "workspace", ws.id, {"name": name})
        return ws

    def get(self, workspace_id: str) -> Workspace | None:
        with self.s.read() as conn:
            return self.s.get(conn, "workspaces", workspace_id, Workspace)

    def list(self) -> list[Workspace]:
        with self.s.read() as conn:
            return self.s.list(conn, "workspaces", Workspace)

    def update(self, workspace_id: str, **changes: Any) -> Workspace | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            current = self.s.get(conn, "workspaces", workspace_id, Workspace)
            if current is None:
                return None
            if not changes:
                return current
            updated = self.s.update(conn, "workspaces", _uid(workspace_id) or "", changes, Workspace)
            self.s.audit(conn, "workspace.updated", "workspace", workspace_id, {"fields": sorted(changes)})
            return updated

    def delete(self, workspace_id: str) -> bool:
        with self.s.write() as conn:
            if self.s.get(conn, "workspaces", workspace_id, Workspace) is None:
                return False
            if self.s.list(conn, "projects", Project, "workspace_id = :w", {"w": _uid(workspace_id)}):
                raise ConflictError("workspace has projects")
            conn.execute(text("DELETE FROM workspaces WHERE id = :id AND tenant_id = :t"),
                         {"id": _uid(workspace_id), "t": self.s.tenant_id})
            self.s.audit(conn, "workspace.deleted", "workspace", workspace_id)
            return True


class _ProjectRepo:
    UPDATABLE = frozenset({"name", "description", "workspace_id", "provider_id", "labels"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, description: str = "", workspace_id: str | None = None,
               provider_id: str | None = None, labels: dict[str, str] | None = None,
               *, enforce_quota: bool = False) -> Project:
        with self.s.write() as conn:
            if enforce_quota:
                self.s.enforce_quota(conn, "projects", "projects")
            if workspace_id is not None and self.s.get(conn, "workspaces", workspace_id, Workspace) is None:
                raise StoreError("workspace not found")
            now = _now()
            project = Project(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now, name=name,
                              description=description, workspace_id=workspace_id, provider_id=provider_id,
                              labels=labels or {})
            self.s.insert(conn, "projects", project.model_dump())
            self.s.audit(conn, "project.created", "project", project.id, {"name": name})
            return project

    def get(self, project_id: str) -> Project | None:
        with self.s.read() as conn:
            return self.s.get(conn, "projects", project_id, Project)

    def list(self, workspace_id: str | None = None) -> list[Project]:
        wid = _uid(workspace_id) if workspace_id is not None else None
        if workspace_id is not None and wid is None:
            return []
        with self.s.read() as conn:
            if wid is None:
                return self.s.list(conn, "projects", Project)
            return self.s.list(conn, "projects", Project, "workspace_id = :w", {"w": wid})

    def update(self, project_id: str, **changes: Any) -> Project | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            if self.s.get(conn, "projects", project_id, Project) is None:
                return None
            if changes.get("workspace_id") and self.s.get(conn, "workspaces", changes["workspace_id"],
                                                          Workspace) is None:
                raise StoreError("workspace not found")
            updated = self.s.update(conn, "projects", _uid(project_id) or "", {**changes, "updated_at": _now()},
                                    Project)
            self.s.audit(conn, "project.updated", "project", project_id, {"fields": sorted(changes)})
            return updated

    def delete(self, project_id: str) -> bool:
        with self.s.write() as conn:
            if self.s.get(conn, "projects", project_id, Project) is None:
                return False
            if self.s.list(conn, "environments", Environment, "project_id = :p", {"p": project_id}):
                raise ConflictError("project has environments")
            conn.execute(text("DELETE FROM projects WHERE id = :id AND tenant_id = :t"),
                         {"id": project_id, "t": self.s.tenant_id})
            self.s.audit(conn, "project.deleted", "project", project_id)
            return True

    def count(self) -> int:
        with self.s.read() as conn:
            return conn.execute(text("SELECT count(*) FROM projects WHERE tenant_id = :t"),
                                {"t": self.s.tenant_id}).scalar_one()


class _EnvironmentRepo:
    UPDATABLE = frozenset({"name", "type", "region"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, project_id: str, name: str, type: EnvironmentType = EnvironmentType.development,
               region: str | None = None, account_id: str | None = None,
               *, enforce_quota: bool = False) -> Environment | None:
        with self.s.write() as conn:
            if enforce_quota:
                self.s.enforce_quota(conn, "environments", "environments")
            if self.s.get(conn, "projects", project_id, Project) is None:
                return None
            if account_id is not None and self.s.get(conn, "accounts", account_id, TenantAccount) is None:
                return None
            if self.s.list(conn, "environments", Environment, "project_id = :p AND name = :n",
                           {"p": project_id, "n": name}):
                raise ConflictError("environment name already used in project")
            env = Environment(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), project_id=project_id,
                              name=name, type=type, region=region, account_id=account_id)
            self.s.insert(conn, "environments", {**env.model_dump(), "type": env.type.value})
            self.s.audit(conn, "environment.created", "environment", env.id, {"project_id": project_id, "name": name})
            return env

    def get(self, environment_id: str) -> Environment | None:
        with self.s.read() as conn:
            return self.s.get(conn, "environments", environment_id, Environment)

    def list(self, project_id: str | None = None) -> list[Environment]:
        pid = _uid(project_id) if project_id is not None else None
        if project_id is not None and pid is None:
            return []
        with self.s.read() as conn:
            if pid is None:
                return self.s.list(conn, "environments", Environment)
            return self.s.list(conn, "environments", Environment, "project_id = :p", {"p": pid})

    def update(self, environment_id: str, **changes: Any) -> Environment | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None:
                return None
            if not changes:
                return env
            new_name = changes.get("name", env.name)
            if any(e.id != env.id for e in self.s.list(conn, "environments", Environment,
                                                       "project_id = :p AND name = :n",
                                                       {"p": env.project_id, "n": new_name})):
                raise ConflictError("environment name already used in project")
            updated = self.s.update(conn, "environments", env.id, changes, Environment)
            self.s.audit(conn, "environment.updated", "environment", environment_id, {"fields": sorted(changes)})
            return updated

    def delete(self, environment_id: str) -> bool:
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None:
                return False
            params = {"e": env.id}
            if (self.s.list(conn, "blueprints", Blueprint, "environment_id = :e", params)
                    or self.s.list(conn, "deployment_runs", DeploymentRun, "environment_id = :e", params)):
                raise ConflictError("environment has blueprints or runs")
            conn.execute(text("DELETE FROM environments WHERE id = :id AND tenant_id = :t"),
                         {"id": env.id, "t": self.s.tenant_id})
            self.s.audit(conn, "environment.deleted", "environment", environment_id)
            return True

    def bind_account(self, environment_id: str, account_id: str) -> Environment | None:
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None or self.s.get(conn, "accounts", account_id, TenantAccount) is None:
                return None
            if env.account_id is not None and env.account_id != account_id:
                raise ConflictError("environment is already bound to another account")
            updated = self.s.update(conn, "environments", env.id, {"account_id": account_id}, Environment)
            self.s.audit(conn, "environment.account_bound", "environment", environment_id,
                         {"account_id": account_id})
            return updated


class _BlueprintRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create_version(self, project_id: str, environment_id: str, components: list[dict[str, Any]],
                       constraints: dict[str, Any] | None = None) -> Blueprint | None:
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None or env.project_id != project_id:
                return None
            current = conn.execute(text("SELECT max(version) FROM blueprints WHERE tenant_id = :t "
                                        "AND environment_id = :e"), {"t": self.s.tenant_id, "e": env.id}).scalar()
            blueprint = Blueprint(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), project_id=project_id,
                                  environment_id=environment_id, version=(current or 0) + 1, components=components,
                                  constraints=constraints or {}, created_by=self.s.ctx.user_id)
            self.s.insert(conn, "blueprints", blueprint.model_dump())
            self.s.audit(conn, "blueprint.version_created", "blueprint", blueprint.id,
                         {"environment_id": environment_id, "version": blueprint.version})
            return blueprint

    def get(self, blueprint_id: str) -> Blueprint | None:
        with self.s.read() as conn:
            return self.s.get(conn, "blueprints", blueprint_id, Blueprint)

    def versions(self, environment_id: str) -> list[Blueprint]:
        eid = _uid(environment_id)
        if eid is None:
            return []
        with self.s.read() as conn:
            return self.s.list(conn, "blueprints", Blueprint, "environment_id = :e", {"e": eid}, order="version")

    def get_version(self, environment_id: str, version: int) -> Blueprint | None:
        eid = _uid(environment_id)
        if eid is None:
            return None
        with self.s.read() as conn:
            rows = self.s.list(conn, "blueprints", Blueprint, "environment_id = :e AND version = :v",
                               {"e": eid, "v": version})
            return rows[0] if rows else None

    def latest(self, environment_id: str) -> Blueprint | None:
        versions = self.versions(environment_id)
        return versions[-1] if versions else None


class _RunRepo:
    UPDATABLE = frozenset({"outputs", "error", "incident_id"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, blueprint_id: str, action: RunAction, plan_run_id: str | None = None,
               incident_id: str | None = None, *, enforce_quota: bool = False) -> DeploymentRun | None:
        with self.s.write() as conn:
            if enforce_quota:
                self.s.enforce_quota(conn, "concurrent_runs", "deployment_runs", "status IN ('queued', 'running')")
            blueprint = self.s.get(conn, "blueprints", blueprint_id, Blueprint)
            if blueprint is None:
                return None
            if plan_run_id is not None and self.s.get(conn, "deployment_runs", plan_run_id, DeploymentRun) is None:
                return None
            if incident_id is not None and self.s.get(conn, "incidents", incident_id, Incident) is None:
                return None
            now = _now()
            run = DeploymentRun(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now,
                                project_id=blueprint.project_id, environment_id=blueprint.environment_id,
                                blueprint_id=blueprint.id, blueprint_version=blueprint.version, action=action,
                                plan_run_id=plan_run_id, incident_id=incident_id, requested_by=self.s.ctx.user_id)
            self.s.insert(conn, "deployment_runs", {**run.model_dump(), "action": action.value,
                                                    "status": run.status.value})
            self.s.audit(conn, f"run.{action.value}_requested", "deployment_run", run.id,
                         {"blueprint_id": blueprint.id, "blueprint_version": blueprint.version})
            return run

    def get(self, run_id: str) -> DeploymentRun | None:
        with self.s.read() as conn:
            return self.s.get(conn, "deployment_runs", run_id, DeploymentRun)

    def list(self, environment_id: str | None = None, status: RunStatus | None = None) -> list[DeploymentRun]:
        eid = _uid(environment_id) if environment_id is not None else None
        if environment_id is not None and eid is None:
            return []
        clauses, params = [], {}
        if eid is not None:
            clauses.append("environment_id = :e")
            params["e"] = eid
        if status is not None:
            clauses.append("status = :s")
            params["s"] = status.value
        with self.s.read() as conn:
            return self.s.list(conn, "deployment_runs", DeploymentRun, " AND ".join(clauses), params)

    def transition(self, run_id: str, status: RunStatus, error: str | None = None,
                   outputs: dict[str, Any] | None = None) -> DeploymentRun | None:
        with self.s.write() as conn:
            run = self.s.get(conn, "deployment_runs", run_id, DeploymentRun)
            if run is None:
                return None
            if run.status in TERMINAL_RUN_STATUSES:
                raise ImmutableRecordError("terminal runs are immutable")
            if status not in RUN_TRANSITIONS[run.status]:
                raise InvalidTransitionError(f"{run.status.value} -> {status.value} is not allowed")
            changes: dict[str, Any] = {"status": status.value, "updated_at": _now()}
            if status == RunStatus.running:
                changes["attempts"] = run.attempts + 1
            if error is not None:
                changes["error"] = error
            if outputs is not None:
                changes["outputs"] = outputs
            updated = self.s.update(conn, "deployment_runs", run.id, changes, DeploymentRun)
            self.s.audit(conn, "run.status_changed", "deployment_run", run_id,
                         {"from": run.status.value, "to": status.value})
            return updated

    def update(self, run_id: str, **changes: Any) -> DeploymentRun | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            run = self.s.get(conn, "deployment_runs", run_id, DeploymentRun)
            if run is None:
                return None
            if run.status in TERMINAL_RUN_STATUSES:
                raise ImmutableRecordError("terminal runs are immutable")
            if changes.get("incident_id") and self.s.get(conn, "incidents", changes["incident_id"], Incident) is None:
                raise StoreError("incident not found")
            updated = self.s.update(conn, "deployment_runs", run.id, {**changes, "updated_at": _now()},
                                    DeploymentRun)
            self.s.audit(conn, "run.updated", "deployment_run", run_id, {"fields": sorted(changes)})
            return updated


class _ApprovalRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, run_id: str, type: ApprovalType) -> Approval | None:
        with self.s.write() as conn:
            if self.s.get(conn, "deployment_runs", run_id, DeploymentRun) is None:
                return None
            approval = Approval(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), run_id=run_id, type=type)
            self.s.insert(conn, "approvals", {**approval.model_dump(), "type": type.value,
                                              "decision": approval.decision.value})
            self.s.audit(conn, "approval.requested", "approval", approval.id,
                         {"run_id": run_id, "type": type.value})
            return approval

    def get(self, approval_id: str) -> Approval | None:
        with self.s.read() as conn:
            return self.s.get(conn, "approvals", approval_id, Approval)

    def list(self, run_id: str | None = None) -> list[Approval]:
        rid = _uid(run_id) if run_id is not None else None
        if run_id is not None and rid is None:
            return []
        with self.s.read() as conn:
            if rid is None:
                return self.s.list(conn, "approvals", Approval)
            return self.s.list(conn, "approvals", Approval, "run_id = :r", {"r": rid})

    def decide(self, approval_id: str, decision: ApprovalDecision, comment: str = "") -> Approval | None:
        if decision == ApprovalDecision.pending:
            raise ValueError("decision must be approved or rejected")
        with self.s.write() as conn:
            approval = self.s.get(conn, "approvals", approval_id, Approval)
            if approval is None:
                return None
            if approval.decision != ApprovalDecision.pending:
                raise ImmutableRecordError("approval already decided")
            updated = self.s.update(conn, "approvals", approval.id,
                                    {"decision": decision.value, "approver": self.s.ctx.user_id,
                                     "comment": comment, "decided_at": _now()}, Approval)
            self.s.audit(conn, f"approval.{decision.value}", "approval", approval_id, {"run_id": approval.run_id})
            return updated


class _ConnectionRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, provider_id: str, name: str, secret_ref: SecretRef,
               metadata: dict[str, str] | None = None) -> Connection:
        if secret_ref.scope != self.s.tenant_id:
            raise StoreError("secret reference scope does not match tenant")
        conn_rec = Connection(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), provider_id=provider_id,
                              name=name, secret_ref=secret_ref, metadata=metadata or {})
        with self.s.write() as conn:
            self.s.insert(conn, "connections", {**conn_rec.model_dump(mode="json"), "created_at": conn_rec.created_at})
            self.s.audit(conn, "connection.created", "connection", conn_rec.id,
                         {"provider_id": provider_id, "name": name})
        return conn_rec

    def get(self, connection_id: str) -> Connection | None:
        with self.s.read() as conn:
            return self.s.get(conn, "connections", connection_id, Connection)

    def list(self) -> list[Connection]:
        with self.s.read() as conn:
            return self.s.list(conn, "connections", Connection)

    def set_status(self, connection_id: str, status: ConnectionStatus) -> Connection | None:
        with self.s.write() as conn:
            current = self.s.get(conn, "connections", connection_id, Connection)
            if current is None:
                return None
            verified = _now() if status == ConnectionStatus.active else current.verified_at
            updated = self.s.update(conn, "connections", current.id, {"status": status.value, "verified_at": verified},
                                    Connection)
            self.s.audit(conn, "connection.status_changed", "connection", connection_id, {"status": status.value})
            return updated


class _AccountRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, provider_id: str, external_id: str, connection_id: str) -> TenantAccount | None:
        with self.s.write() as conn:
            parent = self.s.get(conn, "connections", connection_id, Connection)
            if parent is None or parent.provider_id != provider_id:
                return None
            account = TenantAccount(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                    provider_id=provider_id, external_id=external_id, connection_id=connection_id)
            self.s.insert(conn, "accounts", {**account.model_dump(), "status": account.status.value})
            self.s.audit(conn, "account.registered", "tenant_account", account.id, {"provider_id": provider_id})
            return account

    def get(self, account_id: str) -> TenantAccount | None:
        with self.s.read() as conn:
            return self.s.get(conn, "accounts", account_id, TenantAccount)

    def list(self) -> list[TenantAccount]:
        with self.s.read() as conn:
            return self.s.list(conn, "accounts", TenantAccount)

    def set_status(self, account_id: str, status: ConnectionStatus) -> TenantAccount | None:
        with self.s.write() as conn:
            current = self.s.get(conn, "accounts", account_id, TenantAccount)
            if current is None:
                return None
            verified = _now() if status == ConnectionStatus.active else current.verified_at
            updated = self.s.update(conn, "accounts", current.id, {"status": status.value, "verified_at": verified},
                                    TenantAccount)
            self.s.audit(conn, "account.status_changed", "tenant_account", account_id, {"status": status.value})
            return updated


class _IncidentRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, severity: str, title: str, resource_id: str | None = None,
               source_ref: str | None = None, environment_id: str | None = None) -> Incident:
        incident = Incident(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), severity=severity,
                            title=title, resource_id=resource_id, source_ref=source_ref,
                            environment_id=environment_id)
        with self.s.write() as conn:
            self.s.insert(conn, "incidents", {**incident.model_dump(), "state": incident.state.value})
            self.s.audit(conn, "incident.opened", "incident", incident.id, {"severity": severity})
        return incident

    def get(self, incident_id: str) -> Incident | None:
        with self.s.read() as conn:
            return self.s.get(conn, "incidents", incident_id, Incident)

    def list(self, state: IncidentState | None = None) -> list[Incident]:
        with self.s.read() as conn:
            if state is None:
                return self.s.list(conn, "incidents", Incident)
            return self.s.list(conn, "incidents", Incident, "state = :s", {"s": state.value})

    def set_state(self, incident_id: str, state: IncidentState) -> Incident | None:
        with self.s.write() as conn:
            current = self.s.get(conn, "incidents", incident_id, Incident)
            if current is None:
                return None
            cleared = (_now() if state in (IncidentState.resolved, IncidentState.cleared)
                       else current.cleared_at)
            updated = self.s.update(conn, "incidents", current.id, {"state": state.value, "cleared_at": cleared},
                                    Incident)
            self.s.audit(conn, "incident.state_changed", "incident", incident_id, {"state": state.value})
            return updated

    def get_by_source_ref(self, source_ref: str) -> Incident | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, "incidents", Incident, "source_ref = :r", {"r": source_ref})
            return rows[0] if rows else None

    def create_or_get(self, severity: str, title: str, resource_id: str | None = None,
                      source_ref: str | None = None, environment_id: str | None = None) -> tuple[Incident, bool]:
        """Return ``(incident, True)`` for a new row, ``(existing, False)`` when ``source_ref`` is already used.
        The partial unique index ``(tenant_id, source_ref)`` decides races: ``ON CONFLICT DO NOTHING`` inserts
        nothing for the loser, which then reads the winner's row."""
        incident = Incident(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), severity=severity,
                            title=title, resource_id=resource_id, source_ref=source_ref,
                            environment_id=environment_id)
        values = {"tenant_id": self.s.tenant_id, **incident.model_dump(), "state": incident.state.value}
        cols = ", ".join(f'"{k}"' for k in values)
        marks = ", ".join(f":{k}" for k in values)
        with self.s.write() as conn:
            inserted = conn.execute(
                text(f"INSERT INTO incidents ({cols}) VALUES ({marks}) "
                     "ON CONFLICT (tenant_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING RETURNING id"),
                values).first()
            if inserted is None:
                rows = self.s.list(conn, "incidents", Incident, "source_ref = :r", {"r": source_ref})
                return rows[0], False
            self.s.audit(conn, "incident.opened", "incident", incident.id, {"severity": severity})
        return incident, True


class _AgentTaskRepo:
    """No audit calls here: ``AgentService`` appends the ``agent.run.*`` events for the same resource id."""
    UPDATABLE = frozenset({"status", "output", "fallback", "error", "completed_at"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, agent_type: str, input: dict[str, Any]) -> AgentTaskRecord:
        record = AgentTaskRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), agent_type=agent_type,
                                 input=input)
        with self.s.write() as conn:
            self.s.insert(conn, "agent_tasks", record.model_dump())
        return record

    def get(self, task_id: str) -> AgentTaskRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, "agent_tasks", task_id, AgentTaskRecord)

    def list(self, agent_type: str | None = None) -> list[AgentTaskRecord]:
        with self.s.read() as conn:
            if agent_type is None:
                return self.s.list(conn, "agent_tasks", AgentTaskRecord)
            return self.s.list(conn, "agent_tasks", AgentTaskRecord, "agent_type = :a", {"a": agent_type})

    def update(self, task_id: str, **changes: Any) -> AgentTaskRecord | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            current = self.s.get(conn, "agent_tasks", task_id, AgentTaskRecord)
            if current is None:
                return None
            if not changes:
                return current
            return self.s.update(conn, "agent_tasks", current.id, changes, AgentTaskRecord)


class _StateBackendRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_id: str, strategy: StateBackendStrategy,
               config: dict[str, Any] | None = None) -> StateBackendRecord | None:
        config = config or {}
        if redact_sensitive_mapping(config) != config:
            raise ValueError("state backend config must not contain secrets")
        strategy = StateBackendStrategy(strategy)
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None:
                return None
            if env.account_id is None:
                raise ConflictError("environment has no bound account")
            if self.s.list(conn, "state_backends", StateBackendRecord, "environment_id = :e", {"e": env.id}):
                raise ConflictError("environment already has a state backend")
            record = StateBackendRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                        environment_id=env.id, account_id=env.account_id, strategy=strategy,
                                        config=config)
            self.s.insert(conn, "state_backends", {**record.model_dump(), "strategy": strategy.value,
                                                   "status": record.status.value})
            self.s.audit(conn, "state_backend.created", "state_backend", record.id,
                         {"environment_id": env.id, "strategy": strategy.value})
            return record

    def replace(self, environment_id: str, strategy: StateBackendStrategy,
                config: dict[str, Any] | None = None) -> StateBackendRecord | None:
        config = config or {}
        if redact_sensitive_mapping(config) != config:
            raise ValueError("state backend config must not contain secrets")
        strategy = StateBackendStrategy(strategy)
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None:
                return None
            rows = self.s.list(conn, "state_backends", StateBackendRecord, "environment_id = :e", {"e": env.id})
            if not rows:
                raise ConflictError("environment has no state backend")
            current = rows[0]
            updated = self.s.update(conn, "state_backends", current.id,
                                    {"strategy": strategy.value, "config": config, "status": "pending",
                                     "verified_at": None, "account_id": env.account_id or current.account_id},
                                    StateBackendRecord)
            self.s.audit(conn, "state_backend.replaced", "state_backend", current.id,
                         {"environment_id": env.id, "old_strategy": current.strategy.value,
                          "new_strategy": strategy.value})
            return updated

    def get(self, backend_id: str) -> StateBackendRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, "state_backends", backend_id, StateBackendRecord)

    def get_for_environment(self, environment_id: str) -> StateBackendRecord | None:
        eid = _uid(environment_id)
        if eid is None:
            return None
        with self.s.read() as conn:
            rows = self.s.list(conn, "state_backends", StateBackendRecord, "environment_id = :e", {"e": eid})
            return rows[0] if rows else None

    def list(self) -> list[StateBackendRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, "state_backends", StateBackendRecord)

    def set_status(self, backend_id: str, status: StateBackendStatus,
                   verified_at: datetime | None = None) -> StateBackendRecord | None:
        status = StateBackendStatus(status)
        with self.s.write() as conn:
            current = self.s.get(conn, "state_backends", backend_id, StateBackendRecord)
            if current is None:
                return None
            if verified_at is not None:
                verified = verified_at
            else:
                verified = _now() if status == StateBackendStatus.active else current.verified_at
            updated = self.s.update(conn, "state_backends", current.id,
                                    {"status": status.value, "verified_at": verified}, StateBackendRecord)
            self.s.audit(conn, "state_backend.status_changed", "state_backend", backend_id, {"status": status.value})
            return updated


def _ids_exist(s: _Scope, conn: SAConnection, table: str, cls: type[T], ids: list[str]) -> bool:
    return all(s.get(conn, table, i, cls) is not None for i in ids)


class _GovernanceProfileRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def _find(self, conn: SAConnection, environment_id: str | None) -> GovernanceProfileRecord | None:
        if environment_id is None:
            rows = self.s.list(conn, "governance_profiles", GovernanceProfileRecord, "environment_id IS NULL")
        else:
            eid = _uid(environment_id)
            if eid is None:
                return None
            rows = self.s.list(conn, "governance_profiles", GovernanceProfileRecord, "environment_id = :e",
                               {"e": eid})
        return rows[0] if rows else None

    def set(self, environment_id: str | None, **fields: Any) -> GovernanceProfileRecord | None:
        unknown = set(fields) - PROFILE_FIELDS
        if unknown:
            raise ValueError(f"fields not settable: {sorted(unknown)}")
        with self.s.write() as conn:
            if environment_id is not None and self.s.get(conn, "environments", environment_id, Environment) is None:
                return None
            existing = self._find(conn, environment_id)
            base = existing.model_dump() if existing else {
                "id": _new_id(), "tenant_id": self.s.tenant_id, "created_at": _now(), "environment_id": environment_id}
            record = GovernanceProfileRecord.model_validate({**base, **fields, "updated_at": _now()})
            if existing is None:
                self.s.insert(conn, "governance_profiles", record.model_dump(exclude={"tenant_id"}))
            else:
                changes = {k: v for k, v in record.model_dump().items()
                           if k in PROFILE_FIELDS or k == "updated_at"}
                record = self.s.update(conn, "governance_profiles", existing.id, changes, GovernanceProfileRecord)
            self.s.audit(conn, "governance_profile.set", "governance_profile", record.id,
                         {"environment_id": environment_id, "fields": sorted(fields)})
            return record

    def get(self, environment_id: str | None) -> GovernanceProfileRecord | None:
        with self.s.read() as conn:
            return self._find(conn, environment_id)

    def list(self) -> list[GovernanceProfileRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, "governance_profiles", GovernanceProfileRecord)


class _PromotionPathRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def _find(self, conn: SAConnection, project_id: str) -> PromotionPathRecord | None:
        pid = _uid(project_id)
        if pid is None:
            return None
        rows = self.s.list(conn, "promotion_paths", PromotionPathRecord, "project_id = :p", {"p": pid})
        return rows[0] if rows else None

    def set(self, project_id: str, ordered_environment_ids: list[str]) -> PromotionPathRecord | None:
        with self.s.write() as conn:
            if self.s.get(conn, "projects", project_id, Project) is None:
                return None
            if not _ids_exist(self.s, conn, "environments", Environment, ordered_environment_ids):
                return None
            ids = [str(_uid(e)) for e in ordered_environment_ids]
            existing = self._find(conn, project_id)
            if existing is None:
                record = PromotionPathRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                             project_id=project_id, ordered_environment_ids=ids, updated_at=_now())
                self.s.insert(conn, "promotion_paths", record.model_dump(exclude={"tenant_id"}))
            else:
                record = self.s.update(conn, "promotion_paths", existing.id,
                                       {"ordered_environment_ids": ids, "updated_at": _now()}, PromotionPathRecord)
            self.s.audit(conn, "promotion_path.set", "promotion_path", record.id,
                         {"project_id": project_id, "environments": len(ids)})
            return record

    def get(self, project_id: str) -> PromotionPathRecord | None:
        with self.s.read() as conn:
            return self._find(conn, project_id)


class _ChangeRequestRepo:
    UPDATABLE = CHANGE_REQUEST_UPDATABLE

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def _open(self, conn: SAConnection, change_request_id: str) -> ChangeRequestRecord | None:
        record = self.s.get(conn, "change_requests", change_request_id, ChangeRequestRecord)
        if record is not None and record.state in TERMINAL_CHANGE_REQUEST_STATES:
            raise ImmutableRecordError("terminal change requests are immutable")
        return record

    def create(self, environment_id: str, plan_run_id: str, blueprint_version: int, details: dict[str, Any],
               kind: ChangeRequestKind = ChangeRequestKind.standard,
               ticket_ref: str | None = None) -> ChangeRequestRecord | None:
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            run = self.s.get(conn, "deployment_runs", plan_run_id, DeploymentRun)
            if env is None or run is None:
                return None
            now = _now()
            record = ChangeRequestRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now,
                                         environment_id=environment_id, project_id=env.project_id, kind=kind,
                                         blueprint_version=blueprint_version, plan_run_id=plan_run_id,
                                         ticket_ref=ticket_ref, requested_by=self.s.ctx.user_id, details=details)
            self.s.insert(conn, "change_requests", record.model_dump())
            self.s.audit(conn, "change_request.created", "change_request", record.id,
                         {"environment_id": environment_id, "plan_run_id": plan_run_id, "kind": kind.value})
            return record

    def get(self, change_request_id: str) -> ChangeRequestRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, "change_requests", change_request_id, ChangeRequestRecord)

    def list(self, environment_id: str | None = None, plan_run_id: str | None = None) -> list[ChangeRequestRecord]:
        clauses, params = [], {}
        for column, value in (("environment_id", environment_id), ("plan_run_id", plan_run_id)):
            if value is None:
                continue
            uid = _uid(value)
            if uid is None:
                return []
            clauses.append(f"{column} = :{column}")
            params[column] = uid
        with self.s.read() as conn:
            return self.s.list(conn, "change_requests", ChangeRequestRecord, " AND ".join(clauses), params)

    def update(self, change_request_id: str, **changes: Any) -> ChangeRequestRecord | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")
        with self.s.write() as conn:
            record = self._open(conn, change_request_id)
            if record is None:
                return None
            if changes.get("apply_run_id") is not None and self.s.get(conn, "deployment_runs",
                                                                      changes["apply_run_id"], DeploymentRun) is None:
                return None
            updated = self.s.update(conn, "change_requests", record.id, {**changes, "updated_at": _now()},
                                    ChangeRequestRecord)
            self.s.audit(conn, "change_request.updated", "change_request", change_request_id,
                         {"fields": sorted(changes)})
            return updated

    def accept_break_glass(self, change_request_id: str, reason: str) -> tuple[ChangeRequestRecord, ReviewTask] | None:
        if not reason.strip():
            raise ValueError("break-glass reason must not be blank")
        with self.s.write() as conn:
            record = self._open(conn, change_request_id)
            if record is None:
                return None
            updated = self.s.update(conn, "change_requests", record.id, {
                "kind": ChangeRequestKind.break_glass, "reason": reason,
                "break_glass_approved_by": self.s.ctx.user_id, "updated_at": _now()}, ChangeRequestRecord)
            task = ReviewTask(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                              change_request_id=change_request_id)
            self.s.insert(conn, "review_tasks", task.model_dump())
            self.s.audit(conn, "break_glass", "change_request", change_request_id,
                         {"reason": reason, "review_task_id": task.id})
            return updated, task
    def close(self, change_request_id: str, state: ChangeRequestState, evidence_ref: str | None,
              evidence_checksum: str | None) -> ChangeRequestRecord | None:
        if state not in TERMINAL_CHANGE_REQUEST_STATES:
            raise ValueError("close needs a terminal state")
        with self.s.write() as conn:
            record = self._open(conn, change_request_id)
            if record is None:
                return None
            updated = self.s.update(conn, "change_requests", record.id, {
                "state": state, "evidence_ref": evidence_ref, "evidence_checksum": evidence_checksum,
                "updated_at": _now()}, ChangeRequestRecord)
            self.s.audit(conn, "change_request.closed", "change_request", change_request_id, {"state": state.value})
            return updated


class _ReviewTaskRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, assignee: str | None = None) -> ReviewTask | None:
        with self.s.write() as conn:
            if self.s.get(conn, "change_requests", change_request_id, ChangeRequestRecord) is None:
                return None
            task = ReviewTask(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                              change_request_id=change_request_id, assignee=assignee)
            self.s.insert(conn, "review_tasks", task.model_dump())
            self.s.audit(conn, "review_task.created", "review_task", task.id,
                         {"change_request_id": change_request_id})
            return task

    def get(self, task_id: str) -> ReviewTask | None:
        with self.s.read() as conn:
            return self.s.get(conn, "review_tasks", task_id, ReviewTask)

    def list(self, change_request_id: str | None = None) -> list[ReviewTask]:
        with self.s.read() as conn:
            if change_request_id is None:
                return self.s.list(conn, "review_tasks", ReviewTask)
            cid = _uid(change_request_id)
            if cid is None:
                return []
            return self.s.list(conn, "review_tasks", ReviewTask, "change_request_id = :c", {"c": cid})

    def set_state(self, task_id: str, state: Literal["open", "done", "overdue"]) -> ReviewTask | None:
        with self.s.write() as conn:
            task = self.s.get(conn, "review_tasks", task_id, ReviewTask)
            if task is None:
                return None
            updated = self.s.update(conn, "review_tasks", task.id, {"state": state}, ReviewTask)
            self.s.audit(conn, "review_task.state_changed", "review_task", task_id, {"state": state})
            return updated

    def set_ticket_ref(self, task_id: str, ticket_ref: str) -> ReviewTask | None:
        with self.s.write() as conn:
            task = self.s.get(conn, "review_tasks", task_id, ReviewTask)
            if task is None:
                return None
            updated = self.s.update(conn, "review_tasks", task.id, {"ticket_ref": ticket_ref}, ReviewTask)
            self.s.audit(conn, "review_task.ticket_set", "review_task", task_id, {"ticket_ref": ticket_ref})
            return updated


class _FreezeRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_ids: list[str], start: datetime, end: datetime,
               reason: str) -> FreezeRecord | None:
        with self.s.write() as conn:
            if not _ids_exist(self.s, conn, "environments", Environment, environment_ids):
                return None
            freeze = FreezeRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                  environment_ids=[str(_uid(e)) for e in environment_ids], start=start, end=end,
                                  reason=reason)
            self.s.insert(conn, "freezes", freeze.model_dump())
            self.s.audit(conn, "freeze.created", "freeze", freeze.id, {"environment_ids": freeze.environment_ids})
            return freeze

    def list(self) -> list[FreezeRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, "freezes", FreezeRecord)


class _IntegrationRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def _find(self, conn: SAConnection, kind: str) -> IntegrationRecord | None:
        rows = self.s.list(conn, "integrations", IntegrationRecord, "kind = :k", {"k": kind})
        return rows[0] if rows else None

    def put(self, kind: str, config: dict[str, Any], secret_ref: SecretRef) -> IntegrationRecord:
        if secret_ref.scope != self.s.tenant_id:
            raise StoreError("secret reference scope does not match tenant")
        with self.s.write() as conn:
            existing = self._find(conn, kind)
            if existing is None:
                record = IntegrationRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), kind=kind,
                                           config=config, secret_ref=secret_ref, updated_at=_now())
                self.s.insert(conn, "integrations", record.model_dump(exclude={"tenant_id"}))
            else:
                record = self.s.update(conn, "integrations", existing.id,
                                       {"config": config, "secret_ref": secret_ref.model_dump(),
                                        "updated_at": _now()}, IntegrationRecord)
            self.s.audit(conn, "integration.put", "integration", record.id, {"kind": kind})
            return record

    def get(self, kind: str) -> IntegrationRecord | None:
        with self.s.read() as conn:
            return self._find(conn, kind)

    def list(self) -> list[IntegrationRecord]:
        with self.s.read() as conn:
            return self.s.list(conn, "integrations", IntegrationRecord)


class _PackageRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, content: dict[str, Any], checksum: str,
               expected_version: int | None = None) -> ImplementationPackageRecord | None:
        with self.s.write() as conn:
            cr = self.s.get(conn, "change_requests", change_request_id, ChangeRequestRecord)
            if cr is None:
                return None
            version = conn.execute(text("SELECT coalesce(max(version), 0) FROM implementation_packages "
                                        "WHERE tenant_id = :t AND change_request_id = :c"),
                                   {"t": self.s.tenant_id, "c": cr.id}).scalar_one() + 1
            if expected_version is not None and expected_version != version:
                raise ConflictError("package version changed")
            record = ImplementationPackageRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                                 change_request_id=cr.id, version=version, content=content,
                                                 checksum=checksum)
            self.s.insert(conn, "implementation_packages", record.model_dump())
            self.s.audit(conn, "package.created", "implementation_package", record.id,
                         {"change_request_id": cr.id, "version": version})
            return record

    def get(self, package_id: str) -> ImplementationPackageRecord | None:
        with self.s.read() as conn:
            return self.s.get(conn, "implementation_packages", package_id, ImplementationPackageRecord)

    def list(self, change_request_id: str) -> list[ImplementationPackageRecord]:
        cid = _uid(change_request_id)
        if cid is None:
            return []
        with self.s.read() as conn:
            return self.s.list(conn, "implementation_packages", ImplementationPackageRecord,
                               "change_request_id = :c", {"c": cid}, order="version")

    def latest(self, change_request_id: str) -> ImplementationPackageRecord | None:
        rows = self.list(change_request_id)
        return rows[-1] if rows else None

    def set_ticket_ref(self, package_id: str, ticket_ref: str) -> ImplementationPackageRecord | None:
        with self.s.write() as conn:
            record = self.s.get(conn, "implementation_packages", package_id, ImplementationPackageRecord)
            if record is None:
                return None
            updated = self.s.update(conn, "implementation_packages", record.id, {"ticket_ref": ticket_ref},
                                    ImplementationPackageRecord)
            self.s.audit(conn, "package.ticket_set", "implementation_package", package_id,
                         {"ticket_ref": ticket_ref})
            return updated


class _EvidenceRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, content: dict[str, Any], checksum: str) -> EvidenceBundleRecord | None:
        with self.s.write() as conn:
            cr = self.s.get(conn, "change_requests", change_request_id, ChangeRequestRecord)
            if cr is None:
                return None
            if self.s.list(conn, "evidence_bundles", EvidenceBundleRecord, "change_request_id = :c", {"c": cr.id}):
                raise ConflictError("change request already has an evidence bundle")
            record = EvidenceBundleRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                          change_request_id=cr.id, content=content, checksum=checksum)
            self.s.insert(conn, "evidence_bundles", record.model_dump())
            self.s.audit(conn, "evidence.created", "evidence_bundle", record.id, {"change_request_id": cr.id})
            return record

    def get_for(self, change_request_id: str) -> EvidenceBundleRecord | None:
        cid = _uid(change_request_id)
        if cid is None:
            return None
        with self.s.read() as conn:
            rows = self.s.list(conn, "evidence_bundles", EvidenceBundleRecord, "change_request_id = :c", {"c": cid})
            return rows[0] if rows else None


class _DriftFindingRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_id: str, summary: dict[str, Any], run_id: str | None = None,
               incident_id: str | None = None) -> DriftFindingRecord | None:
        with self.s.write() as conn:
            env = self.s.get(conn, "environments", environment_id, Environment)
            if env is None:
                return None
            if run_id is not None and self.s.get(conn, "deployment_runs", run_id, DeploymentRun) is None:
                return None
            if incident_id is not None and self.s.get(conn, "incidents", incident_id, Incident) is None:
                return None
            now = _now()
            record = DriftFindingRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now,
                                        environment_id=env.id, run_id=run_id, summary=summary, detected_at=now,
                                        incident_id=incident_id)
            self.s.insert(conn, "drift_findings", record.model_dump())
            self.s.audit(conn, "drift_finding.created", "drift_finding", record.id, {"environment_id": env.id})
            return record

    def list(self, environment_id: str | None = None) -> list[DriftFindingRecord]:
        with self.s.read() as conn:
            if environment_id is None:
                return self.s.list(conn, "drift_findings", DriftFindingRecord)
            eid = _uid(environment_id)
            if eid is None:
                return []
            return self.s.list(conn, "drift_findings", DriftFindingRecord, "environment_id = :e", {"e": eid})


class _RunLogRepo:
    """No audit events. Appending is allowed for suspended tenants, like ``audit.append``, so workers can log."""
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def append(self, run_id: str, level: str, message: str,
               fields: dict[str, Any] | None = None) -> RunLogRecord | None:
        rid = _uid(run_id)
        if rid is None:
            return None
        with self.s.read() as conn:
            if self.s.get(conn, "deployment_runs", rid, DeploymentRun) is None:
                return None
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:r, 0))"), {"r": rid})
            seq = conn.execute(text("SELECT coalesce(max(seq), 0) + 1 FROM run_logs "
                                    "WHERE tenant_id = :t AND run_id = :r"),
                               {"t": self.s.tenant_id, "r": rid}).scalar_one()
            record = RunLogRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), run_id=rid,
                                  seq=seq, level=level, message=message, fields=fields or {})
            self.s.insert(conn, "run_logs", record.model_dump())
            return record

    def list(self, run_id: str, after_seq: int = 0, limit: int | None = None) -> list[RunLogRecord]:
        rid = _uid(run_id)
        if rid is None:
            return []
        suffix = "" if limit is None else f" LIMIT {max(int(limit), 0)}"
        with self.s.read() as conn:
            rows = conn.execute(text("SELECT * FROM run_logs WHERE tenant_id = :t AND run_id = :r AND seq > :a "
                                     f"ORDER BY seq{suffix}"),
                                {"t": self.s.tenant_id, "r": rid, "a": after_seq}).all()
            return [_build(RunLogRecord, r) for r in rows]


class _AuditRepo:
    """Append and read only. There is deliberately no update or delete."""

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def append(self, action: str, resource_type: str, resource_id: str,
               metadata: dict[str, Any] | None = None) -> AuditEvent:
        # Allowed for suspended tenants so that rejected attempts can still be recorded.
        with self.s.read() as conn:
            self.s.lock(conn)
            return self.s.audit(conn, action, resource_type, resource_id, metadata)

    def list(self, resource_type: str | None = None, resource_id: str | None = None) -> list[AuditEvent]:
        clauses, params = [], {}
        if resource_type is not None:
            clauses.append("resource_type = :rt")
            params["rt"] = resource_type
        if resource_id is not None:
            clauses.append("resource_id = :ri")
            params["ri"] = resource_id
        with self.s.read() as conn:
            return self.s.list(conn, "audit_events", AuditEvent, " AND ".join(clauses), params, order="seq")

    def first_broken_link(self) -> int | None:
        with self.s.read() as conn:
            return first_broken_link(self.s.list(conn, "audit_events", AuditEvent, order="seq"))


class _UsageRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def record(self, kind: str, quantity: float, resource_id: str | None = None) -> UsageRecord:
        rec = UsageRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), kind=kind,
                          quantity=quantity, resource_id=resource_id)
        with self.s.write() as conn:
            self.s.insert(conn, "usage_records", rec.model_dump())
            self.s.audit(conn, "usage.recorded", "usage_record", rec.id, {"kind": kind, "quantity": quantity})
        return rec

    def list(self, kind: str | None = None) -> list[UsageRecord]:
        with self.s.read() as conn:
            if kind is None:
                return self.s.list(conn, "usage_records", UsageRecord)
            return self.s.list(conn, "usage_records", UsageRecord, "kind = :k", {"k": kind})


class _QuotaRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, name: str, limit: int) -> Quota:
        with self.s.write() as conn:
            row = conn.execute(text(
                'INSERT INTO quotas (id, tenant_id, name, "limit", created_at) VALUES (:id, :t, :n, :l, :c) '
                'ON CONFLICT (tenant_id, name) DO UPDATE SET "limit" = EXCLUDED."limit" RETURNING *'),
                {"id": _new_id(), "t": self.s.tenant_id, "n": name, "l": limit, "c": _now()}).one()
            quota = _build(Quota, row)
            self.s.audit(conn, "quota.set", "quota", quota.id, {"name": name, "limit": limit})
            return quota

    def get(self, name: str) -> Quota | None:
        with self.s.read() as conn:
            rows = self.s.list(conn, "quotas", Quota, "name = :n", {"n": name})
            return rows[0] if rows else None

    def list(self) -> list[Quota]:
        with self.s.read() as conn:
            return self.s.list(conn, "quotas", Quota)


class PostgresTenantRepository:
    def __init__(self, repo: PostgresRepository, ctx: TenantContext) -> None:
        scope = _Scope(repo, ctx)
        self.ctx = ctx
        self.workspaces = _WorkspaceRepo(scope)
        self.projects = _ProjectRepo(scope)
        self.environments = _EnvironmentRepo(scope)
        self.blueprints = _BlueprintRepo(scope)
        self.runs = _RunRepo(scope)
        self.approvals = _ApprovalRepo(scope)
        self.connections = _ConnectionRepo(scope)
        self.accounts = _AccountRepo(scope)
        self.incidents = _IncidentRepo(scope)
        self.agent_tasks = _AgentTaskRepo(scope)
        self.state_backends = _StateBackendRepo(scope)
        self.run_logs = _RunLogRepo(scope)
        self.governance_profiles = _GovernanceProfileRepo(scope)
        self.promotion_paths = _PromotionPathRepo(scope)
        self.change_requests = _ChangeRequestRepo(scope)
        self.review_tasks = _ReviewTaskRepo(scope)
        self.freezes = _FreezeRepo(scope)
        self.integrations = _IntegrationRepo(scope)
        self.packages = _PackageRepo(scope)
        self.evidence = _EvidenceRepo(scope)
        self.drift_findings = _DriftFindingRepo(scope)
        self.audit = _AuditRepo(scope)
        self.usage = _UsageRepo(scope)
        self.quotas = _QuotaRepo(scope)
        self.remediations = _RemediationRepo(scope)
        self.notification_channels = _NotificationChannelRepo(scope)
        self.dataobs_registrations = _DataObsRegistrationRepo(scope)
        self.connector_integrations = _ConnectorIntegrationRepo(scope)
        self.access_requests = _AccessRequestRepo(scope)
        self.access_grants = _AccessGrantRepo(scope)
        self.platform_resources = _PlatformResourceRepo(scope)
        self.connector_plugins = _ConnectorPluginRepo(scope)
        self.triage = _TriageRepo(scope)
        self.access_notices = _AccessNoticeRepo(scope)
        self.webhook_throttle = _WebhookThrottleRepo(scope)
        self.realms = _RealmRepo(scope)
        self.role_mappings = _RoleMappingRepo(scope)
        self.local_users = _LocalUserRepo(scope)
        self.auth_sessions = _SessionRepo(scope)
        self.sre = _SreRepo(scope)


class _TenantAdminRepo:
    def __init__(self, repo: PostgresRepository) -> None:
        self.r = repo

    def create(self, name: str, settings: dict[str, Any] | None = None, tenant_id: str | None = None) -> Tenant:
        tid = _uid(tenant_id) if tenant_id is not None else _new_id()
        if tid is None:
            raise StoreError("tenant id must be a UUID")
        tenant = Tenant(id=tid, created_at=_now(), name=name, settings=settings or {})
        with self.r._session(self.r.platform_role) as conn:
            if conn.execute(text("SELECT 1 FROM tenants WHERE id = :id"), {"id": tid}).first():
                raise ConflictError("tenant already exists")
            _insert(conn, "tenants", {**tenant.model_dump(), "status": tenant.status.value})
        return tenant

    def get(self, tenant_id: str) -> Tenant | None:
        tid = _uid(tenant_id)
        if tid is None:
            return None
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text("SELECT * FROM tenants WHERE id = :id"), {"id": tid}).first()
            return _build(Tenant, row) if row else None

    def list(self) -> list[Tenant]:
        with self.r._session(self.r.platform_role) as conn:
            return [_build(Tenant, r) for r in conn.execute(text("SELECT * FROM tenants ORDER BY created_at, id"))]

    def set_status(self, tenant_id: str, status: TenantStatus) -> Tenant | None:
        tid = _uid(tenant_id)
        if tid is None:
            return None
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text("UPDATE tenants SET status = :s WHERE id = :id RETURNING *"),
                               {"s": status.value, "id": tid}).first()
            return _build(Tenant, row) if row else None


class _UserAdminRepo:
    def __init__(self, repo: PostgresRepository) -> None:
        self.r = repo

    def create(self, email: str, display_name: str = "", idp_subject: str | None = None) -> User:
        user = User(id=_new_id(), created_at=_now(), email=email, display_name=display_name, idp_subject=idp_subject)
        with self.r._session(self.r.platform_role) as conn:
            if conn.execute(text("SELECT 1 FROM users WHERE email = :e"), {"e": email}).first():
                raise ConflictError("user already exists")
            _insert(conn, "users", user.model_dump())
        return user

    def get(self, user_id: str) -> User | None:
        uid = _uid(user_id)
        if uid is None:
            return None
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text("SELECT * FROM users WHERE id = :id"), {"id": uid}).first()
            return _build(User, row) if row else None

    def get_by_subject(self, idp_subject: str) -> User | None:
        if not idp_subject:
            return None
        with self.r._session(self.r.platform_role) as conn:
            row = conn.execute(text("SELECT * FROM users WHERE idp_subject = :s ORDER BY created_at, id LIMIT 1"),
                               {"s": idp_subject}).first()
            return _build(User, row) if row else None

    def add_membership(self, tenant_id: str, user_id: str, role: Role) -> Membership:
        tid, uid = _uid(tenant_id), _uid(user_id)
        if tid is None or uid is None:
            raise StoreError("unknown tenant or user")
        membership = Membership(id=_new_id(), tenant_id=tid, created_at=_now(), user_id=uid, role=role)
        with self.r._session(self.r.platform_role) as conn:
            if not (conn.execute(text("SELECT 1 FROM tenants WHERE id = :t"), {"t": tid}).first()
                    and conn.execute(text("SELECT 1 FROM users WHERE id = :u"), {"u": uid}).first()):
                raise StoreError("unknown tenant or user")
            if conn.execute(text("SELECT 1 FROM memberships WHERE tenant_id = :t AND user_id = :u"),
                            {"t": tid, "u": uid}).first():
                raise ConflictError("membership already exists")
            _insert(conn, "memberships", {**membership.model_dump(), "role": membership.role.value})
        return membership

    def memberships(self, user_id: str) -> list[Membership]:
        uid = _uid(user_id)
        if uid is None:
            return []
        with self.r._session(self.r.platform_role) as conn:
            rows = conn.execute(text("SELECT * FROM memberships WHERE user_id = :u ORDER BY created_at, id"),
                                {"u": uid}).all()
            return [_build(Membership, r) for r in rows]


class PostgresPlatformRepository:
    def __init__(self, repo: PostgresRepository) -> None:
        self.tenants = _TenantAdminRepo(repo)
        self.users = _UserAdminRepo(repo)
        self.dataobs_registrations = _PlatformDataObsRegistrations(repo)
        self.realms = _PlatformRealmRepo(repo)
        self.signing_keys = _SigningKeyRepo(repo)
