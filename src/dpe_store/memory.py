"""In-memory implementation of the repository contract. Used by tests and local development mode."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar
from uuid import uuid4

from dpe.secrets import redact_sensitive_mapping, shape_scrubber
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store.audit_chain import GENESIS_HASH, compute_hash, first_broken_link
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
    RunLogRecord,
    ReviewTask,
    RunStatus,
    SecretRef,
    StateBackendRecord,
    StateBackendStatus,
    StateBackendStrategy,
    Tenant,
    TenantAccount,
    TenantRecord,
    UsageRecord,
    User,
    Workspace,
)
from dpe_store.memory_auth import (
    _LocalUserRepo,
    _PlatformRealmRepo,
    _RealmRepo,
    _RoleMappingRepo,
    _SessionRepo,
    _SigningKeyRepo,
)
from dpe_store.memory_ext import (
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
from dpe_store.memory_sre import _SreRepo
from dpe_store.protocol import (
    ConflictError,
    ImmutableRecordError,
    InvalidTransitionError,
    QuotaExceededError,
    StoreError,
)

T = TypeVar("T", bound=TenantRecord)
PROFILE_FIELDS = frozenset(GovernanceProfileRecord.model_fields) - {"id", "tenant_id", "created_at", "environment_id",
                                                                    "updated_at"}
CHANGE_REQUEST_UPDATABLE = frozenset({"ticket_ref", "apply_run_id"})


class TenantSuspendedError(StoreError):
    """Raised when a suspended tenant attempts a write."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


class _Data:
    """Shared storage for all tenants. Only reachable through tenant-bound views."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.tenants: dict[str, Tenant] = {}
        self.users: dict[str, User] = {}
        self.memberships: dict[str, Membership] = {}
        self.tables: dict[str, dict[str, TenantRecord]] = {}
        self.audit: dict[str, list[AuditEvent]] = {}

    def table(self, name: str) -> dict[str, TenantRecord]:
        return self.tables.setdefault(name, {})


class _Scope:
    """Tenant-bound helper: every lookup and write goes through the tenant filter here."""

    def __init__(self, data: _Data, ctx: TenantContext) -> None:
        self.data = data
        self.ctx = ctx

    @property
    def tenant_id(self) -> str:
        return self.ctx.tenant_id

    def get(self, table: str, record_id: str, cls: type[T]) -> T | None:
        record = self.data.table(table).get(record_id)
        if record is None or record.tenant_id != self.tenant_id or not isinstance(record, cls):
            return None
        return record

    def list(self, table: str, cls: type[T], predicate: Callable[[T], bool] | None = None) -> list[T]:
        rows = [r for r in self.data.table(table).values() if r.tenant_id == self.tenant_id and isinstance(r, cls)]
        rows = [r for r in rows if predicate is None or predicate(r)]
        return sorted(rows, key=lambda r: (r.created_at, r.id))

    def put(self, table: str, record: TenantRecord) -> None:
        if record.tenant_id != self.tenant_id:
            raise StoreError("record tenant does not match context")
        self.data.table(table)[record.id] = record

    def check_writable(self) -> None:
        tenant = self.data.tenants.get(self.tenant_id)
        if self.ctx.is_suspended or (tenant is not None and tenant.status == TenantStatus.suspended):
            raise TenantSuspendedError("tenant_suspended")

    def audit(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any] | None = None
              ) -> AuditEvent:
        chain = self.data.audit.setdefault(self.tenant_id, [])
        prev_hash = chain[-1].hash if chain else GENESIS_HASH
        fields: dict[str, Any] = {
            "id": _new_id(),
            "tenant_id": self.tenant_id,
            "seq": len(chain) + 1,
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
        chain.append(event)
        return event

    def enforce_quota(self, name: str, used: Callable[[], int]) -> None:
        """Raise QuotaExceededError when ``used()`` has reached the tenant's limit. Call inside ``mutate``."""
        quota = next((q for q in self.list("quotas", Quota) if q.name == name), None)
        if quota is not None and used() >= quota.limit:
            raise QuotaExceededError(name, quota.limit)

    def mutate(self, fn: Callable[[], Any]) -> Any:
        with self.data.lock:
            self.check_writable()
            return fn()


class _WorkspaceRepo:
    TABLE = "workspaces"
    UPDATABLE = frozenset({"name", "description"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, description: str = "", owner: str | None = None) -> Workspace:
        def op() -> Workspace:
            ws = Workspace(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), name=name,
                           description=description, owner=owner)
            self.s.put(self.TABLE, ws)
            self.s.audit("workspace.created", "workspace", ws.id, {"name": name})
            return ws
        return self.s.mutate(op)

    def get(self, workspace_id: str) -> Workspace | None:
        return self.s.get(self.TABLE, workspace_id, Workspace)

    def list(self) -> list[Workspace]:
        return self.s.list(self.TABLE, Workspace)

    def update(self, workspace_id: str, **changes: Any) -> Workspace | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> Workspace | None:
            ws = self.get(workspace_id)
            if ws is None:
                return None
            if not changes:
                return ws
            updated = ws.model_copy(update=changes)
            self.s.put(self.TABLE, updated)
            self.s.audit("workspace.updated", "workspace", workspace_id, {"fields": sorted(changes)})
            return updated
        return self.s.mutate(op)

    def delete(self, workspace_id: str) -> bool:
        def op() -> bool:
            if self.get(workspace_id) is None:
                return False
            if self.s.list("projects", Project, lambda p: p.workspace_id == workspace_id):
                raise ConflictError("workspace has projects")
            del self.s.data.table(self.TABLE)[workspace_id]
            self.s.audit("workspace.deleted", "workspace", workspace_id)
            return True
        return self.s.mutate(op)


class _ProjectRepo:
    TABLE = "projects"
    UPDATABLE = frozenset({"name", "description", "workspace_id", "provider_id", "labels"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, name: str, description: str = "", workspace_id: str | None = None,
               provider_id: str | None = None, labels: dict[str, str] | None = None,
               *, enforce_quota: bool = False) -> Project:
        def op() -> Project:
            if enforce_quota:
                self.s.enforce_quota("projects", self.count)
            if workspace_id is not None and self.s.get("workspaces", workspace_id, Workspace) is None:
                raise StoreError("workspace not found")
            now = _now()
            project = Project(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now, name=name,
                              description=description, workspace_id=workspace_id, provider_id=provider_id,
                              labels=labels or {})
            self.s.put(self.TABLE, project)
            self.s.audit("project.created", "project", project.id, {"name": name})
            return project
        return self.s.mutate(op)

    def get(self, project_id: str) -> Project | None:
        return self.s.get(self.TABLE, project_id, Project)

    def list(self, workspace_id: str | None = None) -> list[Project]:
        return self.s.list(self.TABLE, Project, lambda p: workspace_id is None or p.workspace_id == workspace_id)

    def update(self, project_id: str, **changes: Any) -> Project | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> Project | None:
            project = self.get(project_id)
            if project is None:
                return None
            if changes.get("workspace_id") and self.s.get("workspaces", changes["workspace_id"], Workspace) is None:
                raise StoreError("workspace not found")
            updated = project.model_copy(update={**changes, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("project.updated", "project", project_id, {"fields": sorted(changes)})
            return updated
        return self.s.mutate(op)

    def delete(self, project_id: str) -> bool:
        def op() -> bool:
            if self.get(project_id) is None:
                return False
            if self.s.list("environments", Environment, lambda e: e.project_id == project_id):
                raise ConflictError("project has environments")
            del self.s.data.table(self.TABLE)[project_id]
            self.s.audit("project.deleted", "project", project_id)
            return True
        return self.s.mutate(op)

    def count(self) -> int:
        return len(self.list())


class _EnvironmentRepo:
    TABLE = "environments"
    UPDATABLE = frozenset({"name", "type", "region"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, project_id: str, name: str, type: EnvironmentType = EnvironmentType.development,
               region: str | None = None, account_id: str | None = None,
               *, enforce_quota: bool = False) -> Environment | None:
        def op() -> Environment | None:
            if enforce_quota:
                self.s.enforce_quota("environments", lambda: len(self.list()))
            if self.s.get("projects", project_id, Project) is None:
                return None
            if account_id is not None and self.s.get("accounts", account_id, TenantAccount) is None:
                return None
            if any(e.name == name for e in self.list(project_id)):
                raise ConflictError("environment name already used in project")
            env = Environment(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), project_id=project_id,
                              name=name, type=type, region=region, account_id=account_id)
            self.s.put(self.TABLE, env)
            self.s.audit("environment.created", "environment", env.id, {"project_id": project_id, "name": name})
            return env
        return self.s.mutate(op)

    def get(self, environment_id: str) -> Environment | None:
        return self.s.get(self.TABLE, environment_id, Environment)

    def list(self, project_id: str | None = None) -> list[Environment]:
        return self.s.list(self.TABLE, Environment, lambda e: project_id is None or e.project_id == project_id)

    def update(self, environment_id: str, **changes: Any) -> Environment | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> Environment | None:
            env = self.get(environment_id)
            if env is None:
                return None
            if not changes:
                return env
            new_name = changes.get("name", env.name)
            if any(e.name == new_name and e.id != environment_id for e in self.list(env.project_id)):
                raise ConflictError("environment name already used in project")
            updated = env.model_copy(update=changes)
            self.s.put(self.TABLE, updated)
            self.s.audit("environment.updated", "environment", environment_id, {"fields": sorted(changes)})
            return updated
        return self.s.mutate(op)

    def delete(self, environment_id: str) -> bool:
        def op() -> bool:
            if self.get(environment_id) is None:
                return False
            has_blueprints = self.s.list("blueprints", Blueprint, lambda b: b.environment_id == environment_id)
            has_runs = self.s.list("runs", DeploymentRun, lambda r: r.environment_id == environment_id)
            if has_blueprints or has_runs:
                raise ConflictError("environment has blueprints or runs")
            del self.s.data.table(self.TABLE)[environment_id]
            self.s.audit("environment.deleted", "environment", environment_id)
            return True
        return self.s.mutate(op)

    def bind_account(self, environment_id: str, account_id: str) -> Environment | None:
        def op() -> Environment | None:
            env = self.get(environment_id)
            if env is None or self.s.get("accounts", account_id, TenantAccount) is None:
                return None
            if env.account_id is not None and env.account_id != account_id:
                raise ConflictError("environment is already bound to another account")
            updated = env.model_copy(update={"account_id": account_id})
            self.s.put(self.TABLE, updated)
            self.s.audit("environment.account_bound", "environment", environment_id, {"account_id": account_id})
            return updated
        return self.s.mutate(op)


class _BlueprintRepo:
    TABLE = "blueprints"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create_version(self, project_id: str, environment_id: str, components: list[dict[str, Any]],
                       constraints: dict[str, Any] | None = None) -> Blueprint | None:
        def op() -> Blueprint | None:
            env = self.s.get("environments", environment_id, Environment)
            if env is None or env.project_id != project_id:
                return None
            latest = self.latest(environment_id)
            blueprint = Blueprint(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), project_id=project_id,
                                  environment_id=environment_id, version=(latest.version + 1) if latest else 1,
                                  components=copy.deepcopy(components),
                                  constraints=copy.deepcopy(constraints) if constraints else {},
                                  created_by=self.s.ctx.user_id)
            self.s.put(self.TABLE, blueprint)
            self.s.audit("blueprint.version_created", "blueprint", blueprint.id,
                         {"environment_id": environment_id, "version": blueprint.version})
            return blueprint.model_copy(deep=True)
        return self.s.mutate(op)

    def get(self, blueprint_id: str) -> Blueprint | None:
        blueprint = self.s.get(self.TABLE, blueprint_id, Blueprint)
        return blueprint.model_copy(deep=True) if blueprint is not None else None

    def versions(self, environment_id: str) -> list[Blueprint]:
        rows = self.s.list(self.TABLE, Blueprint, lambda b: b.environment_id == environment_id)
        return [b.model_copy(deep=True) for b in sorted(rows, key=lambda b: b.version)]

    def get_version(self, environment_id: str, version: int) -> Blueprint | None:
        return next((b for b in self.versions(environment_id) if b.version == version), None)

    def latest(self, environment_id: str) -> Blueprint | None:
        versions = self.versions(environment_id)
        return versions[-1] if versions else None


class _RunRepo:
    TABLE = "runs"
    UPDATABLE = frozenset({"outputs", "error", "incident_id"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, blueprint_id: str, action: RunAction, plan_run_id: str | None = None,
               incident_id: str | None = None, *, enforce_quota: bool = False) -> DeploymentRun | None:
        def op() -> DeploymentRun | None:
            if enforce_quota:
                active = (RunStatus.queued, RunStatus.running)
                self.s.enforce_quota("concurrent_runs", lambda: len(self.list_active(active)))
            blueprint = self.s.get("blueprints", blueprint_id, Blueprint)
            if blueprint is None:
                return None
            if plan_run_id is not None and self.get(plan_run_id) is None:
                return None
            if incident_id is not None and self.s.get("incidents", incident_id, Incident) is None:
                return None
            now = _now()
            run = DeploymentRun(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now,
                                project_id=blueprint.project_id, environment_id=blueprint.environment_id,
                                blueprint_id=blueprint.id, blueprint_version=blueprint.version, action=action,
                                plan_run_id=plan_run_id, incident_id=incident_id, requested_by=self.s.ctx.user_id)
            self.s.put(self.TABLE, run)
            self.s.audit(f"run.{action.value}_requested", "deployment_run", run.id,
                         {"blueprint_id": blueprint.id, "blueprint_version": blueprint.version})
            return run
        return self.s.mutate(op)

    def get(self, run_id: str) -> DeploymentRun | None:
        return self.s.get(self.TABLE, run_id, DeploymentRun)

    def list_active(self, statuses: tuple[RunStatus, ...]) -> list[DeploymentRun]:
        return self.s.list(self.TABLE, DeploymentRun, lambda r: r.status in statuses)

    def list(self, environment_id: str | None = None, status: RunStatus | None = None) -> list[DeploymentRun]:
        return self.s.list(self.TABLE, DeploymentRun, lambda r: (environment_id is None or r.environment_id ==
                                                                 environment_id) and (status is None or r.status ==
                                                                                      status))

    def transition(self, run_id: str, status: RunStatus, error: str | None = None,
                   outputs: dict[str, Any] | None = None) -> DeploymentRun | None:
        def op() -> DeploymentRun | None:
            run = self.get(run_id)
            if run is None:
                return None
            if run.status in TERMINAL_RUN_STATUSES:
                raise ImmutableRecordError("terminal runs are immutable")
            if status not in RUN_TRANSITIONS[run.status]:
                raise InvalidTransitionError(f"{run.status.value} -> {status.value} is not allowed")
            changes: dict[str, Any] = {"status": status, "updated_at": _now()}
            if status == RunStatus.running:
                changes["attempts"] = run.attempts + 1
            if error is not None:
                changes["error"] = error
            if outputs is not None:
                changes["outputs"] = outputs
            updated = run.model_copy(update=changes)
            self.s.put(self.TABLE, updated)
            self.s.audit("run.status_changed", "deployment_run", run_id,
                         {"from": run.status.value, "to": status.value})
            return updated
        return self.s.mutate(op)

    def update(self, run_id: str, **changes: Any) -> DeploymentRun | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> DeploymentRun | None:
            run = self.get(run_id)
            if run is None:
                return None
            if run.status in TERMINAL_RUN_STATUSES:
                raise ImmutableRecordError("terminal runs are immutable")
            updated = run.model_copy(update={**changes, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("run.updated", "deployment_run", run_id, {"fields": sorted(changes)})
            return updated
        return self.s.mutate(op)


class _ApprovalRepo:
    TABLE = "approvals"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, run_id: str, type: ApprovalType) -> Approval | None:
        def op() -> Approval | None:
            if self.s.get("runs", run_id, DeploymentRun) is None:
                return None
            approval = Approval(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), run_id=run_id, type=type)
            self.s.put(self.TABLE, approval)
            self.s.audit("approval.requested", "approval", approval.id, {"run_id": run_id, "type": type.value})
            return approval
        return self.s.mutate(op)

    def get(self, approval_id: str) -> Approval | None:
        return self.s.get(self.TABLE, approval_id, Approval)

    def list(self, run_id: str | None = None) -> list[Approval]:
        return self.s.list(self.TABLE, Approval, lambda a: run_id is None or a.run_id == run_id)

    def decide(self, approval_id: str, decision: ApprovalDecision, comment: str = "") -> Approval | None:
        if decision == ApprovalDecision.pending:
            raise ValueError("decision must be approved or rejected")

        def op() -> Approval | None:
            approval = self.get(approval_id)
            if approval is None:
                return None
            if approval.decision != ApprovalDecision.pending:
                raise ImmutableRecordError("approval already decided")
            updated = approval.model_copy(update={"decision": decision, "approver": self.s.ctx.user_id,
                                                  "comment": comment, "decided_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit(f"approval.{decision.value}", "approval", approval_id, {"run_id": approval.run_id})
            return updated
        return self.s.mutate(op)


class _ConnectionRepo:
    TABLE = "connections"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, provider_id: str, name: str, secret_ref: SecretRef,
               metadata: dict[str, str] | None = None) -> Connection:
        if secret_ref.scope != self.s.tenant_id:
            raise StoreError("secret reference scope does not match tenant")

        def op() -> Connection:
            conn = Connection(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), provider_id=provider_id,
                              name=name, secret_ref=secret_ref, metadata=metadata or {})
            self.s.put(self.TABLE, conn)
            self.s.audit("connection.created", "connection", conn.id, {"provider_id": provider_id, "name": name})
            return conn
        return self.s.mutate(op)

    def get(self, connection_id: str) -> Connection | None:
        return self.s.get(self.TABLE, connection_id, Connection)

    def list(self) -> list[Connection]:
        return self.s.list(self.TABLE, Connection)

    def set_status(self, connection_id: str, status: ConnectionStatus) -> Connection | None:
        def op() -> Connection | None:
            conn = self.get(connection_id)
            if conn is None:
                return None
            verified = _now() if status == ConnectionStatus.active else conn.verified_at
            updated = conn.model_copy(update={"status": status, "verified_at": verified})
            self.s.put(self.TABLE, updated)
            self.s.audit("connection.status_changed", "connection", connection_id, {"status": status.value})
            return updated
        return self.s.mutate(op)


class _AccountRepo:
    TABLE = "accounts"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, provider_id: str, external_id: str, connection_id: str) -> TenantAccount | None:
        def op() -> TenantAccount | None:
            conn = self.s.get("connections", connection_id, Connection)
            if conn is None or conn.provider_id != provider_id:
                return None
            account = TenantAccount(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                    provider_id=provider_id, external_id=external_id, connection_id=connection_id)
            self.s.put(self.TABLE, account)
            self.s.audit("account.registered", "tenant_account", account.id, {"provider_id": provider_id})
            return account
        return self.s.mutate(op)

    def get(self, account_id: str) -> TenantAccount | None:
        return self.s.get(self.TABLE, account_id, TenantAccount)

    def list(self) -> list[TenantAccount]:
        return self.s.list(self.TABLE, TenantAccount)

    def set_status(self, account_id: str, status: ConnectionStatus) -> TenantAccount | None:
        def op() -> TenantAccount | None:
            account = self.get(account_id)
            if account is None:
                return None
            verified = _now() if status == ConnectionStatus.active else account.verified_at
            updated = account.model_copy(update={"status": status, "verified_at": verified})
            self.s.put(self.TABLE, updated)
            self.s.audit("account.status_changed", "tenant_account", account_id, {"status": status.value})
            return updated
        return self.s.mutate(op)


class _IncidentRepo:
    TABLE = "incidents"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, severity: str, title: str, resource_id: str | None = None,
               source_ref: str | None = None, environment_id: str | None = None) -> Incident:
        def op() -> Incident:
            incident = Incident(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), severity=severity,
                                title=title, resource_id=resource_id, source_ref=source_ref,
                                environment_id=environment_id)
            self.s.put(self.TABLE, incident)
            self.s.audit("incident.opened", "incident", incident.id, {"severity": severity})
            return incident
        return self.s.mutate(op)

    def get(self, incident_id: str) -> Incident | None:
        return self.s.get(self.TABLE, incident_id, Incident)

    def list(self, state: IncidentState | None = None) -> list[Incident]:
        return self.s.list(self.TABLE, Incident, lambda i: state is None or i.state == state)

    def set_state(self, incident_id: str, state: IncidentState) -> Incident | None:
        def op() -> Incident | None:
            incident = self.get(incident_id)
            if incident is None:
                return None
            cleared = (_now() if state in (IncidentState.resolved, IncidentState.cleared)
                       else incident.cleared_at)
            updated = incident.model_copy(update={"state": state, "cleared_at": cleared})
            self.s.put(self.TABLE, updated)
            self.s.audit("incident.state_changed", "incident", incident_id, {"state": state.value})
            return updated
        return self.s.mutate(op)

    def get_by_source_ref(self, source_ref: str) -> Incident | None:
        return next((i for i in self.list() if i.source_ref == source_ref), None)

    def create_or_get(self, severity: str, title: str, resource_id: str | None = None,
                      source_ref: str | None = None, environment_id: str | None = None) -> tuple[Incident, bool]:
        """Return ``(incident, True)`` for a new row, ``(existing, False)`` when ``source_ref`` is already used."""
        def op() -> tuple[Incident, bool]:
            existing = self.get_by_source_ref(source_ref) if source_ref is not None else None
            if existing is not None:
                return existing, False
            return self.create(severity, title, resource_id, source_ref, environment_id), True
        return self.s.mutate(op)


class _AgentTaskRepo:
    """No audit calls here: ``AgentService`` appends the ``agent.run.*`` events for the same resource id."""
    TABLE = "agent_tasks"
    UPDATABLE = frozenset({"status", "output", "fallback", "error", "completed_at"})

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, agent_type: str, input: dict[str, Any]) -> AgentTaskRecord:
        def op() -> AgentTaskRecord:
            record = AgentTaskRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                     agent_type=agent_type, input=copy.deepcopy(input))
            self.s.put(self.TABLE, record)
            return record
        return self.s.mutate(op)

    def get(self, task_id: str) -> AgentTaskRecord | None:
        return self.s.get(self.TABLE, task_id, AgentTaskRecord)

    def list(self, agent_type: str | None = None) -> list[AgentTaskRecord]:
        return self.s.list(self.TABLE, AgentTaskRecord, lambda t: agent_type is None or t.agent_type == agent_type)

    def update(self, task_id: str, **changes: Any) -> AgentTaskRecord | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> AgentTaskRecord | None:
            record = self.get(task_id)
            if record is None:
                return None
            updated = record.model_copy(update=copy.deepcopy(changes))
            self.s.put(self.TABLE, updated)
            return updated
        return self.s.mutate(op)


class _StateBackendRepo:
    TABLE = "state_backends"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_id: str, strategy: StateBackendStrategy,
               config: dict[str, Any] | None = None) -> StateBackendRecord | None:
        config = copy.deepcopy(config or {})
        if redact_sensitive_mapping(config) != config:
            raise ValueError("state backend config must not contain secrets")

        def op() -> StateBackendRecord | None:
            env = self.s.get("environments", environment_id, Environment)
            if env is None:
                return None
            if env.account_id is None:
                raise ConflictError("environment has no bound account")
            if self.get_for_environment(env.id) is not None:
                raise ConflictError("environment already has a state backend")
            record = StateBackendRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                        environment_id=env.id, account_id=env.account_id,
                                        strategy=StateBackendStrategy(strategy), config=config)
            self.s.put(self.TABLE, record)
            self.s.audit("state_backend.created", "state_backend", record.id,
                         {"environment_id": env.id, "strategy": record.strategy.value})
            return record
        return self.s.mutate(op)

    def replace(self, environment_id: str, strategy: StateBackendStrategy,
                config: dict[str, Any] | None = None) -> StateBackendRecord | None:
        config = copy.deepcopy(config or {})
        if redact_sensitive_mapping(config) != config:
            raise ValueError("state backend config must not contain secrets")

        def op() -> StateBackendRecord | None:
            env = self.s.get("environments", environment_id, Environment)
            if env is None:
                return None
            current = self.get_for_environment(env.id)
            if current is None:
                raise ConflictError("environment has no state backend")
            updated = current.model_copy(update={"strategy": StateBackendStrategy(strategy), "config": config,
                                                 "account_id": env.account_id or current.account_id,
                                                 "status": StateBackendStatus.pending, "verified_at": None})
            self.s.put(self.TABLE, updated)
            self.s.audit("state_backend.replaced", "state_backend", current.id,
                         {"environment_id": env.id, "old_strategy": current.strategy.value,
                          "new_strategy": updated.strategy.value})
            return updated
        return self.s.mutate(op)

    def get(self, backend_id: str) -> StateBackendRecord | None:
        return self.s.get(self.TABLE, backend_id, StateBackendRecord)

    def get_for_environment(self, environment_id: str) -> StateBackendRecord | None:
        return next(iter(self.s.list(self.TABLE, StateBackendRecord, lambda b: b.environment_id == environment_id)),
                    None)

    def list(self) -> list[StateBackendRecord]:
        return self.s.list(self.TABLE, StateBackendRecord)

    def set_status(self, backend_id: str, status: StateBackendStatus,
                   verified_at: datetime | None = None) -> StateBackendRecord | None:
        def op() -> StateBackendRecord | None:
            current = self.get(backend_id)
            if current is None:
                return None
            status_value = StateBackendStatus(status)
            if verified_at is not None:
                verified = verified_at
            else:
                verified = _now() if status_value == StateBackendStatus.active else current.verified_at
            updated = current.model_copy(update={"status": status_value, "verified_at": verified})
            self.s.put(self.TABLE, updated)
            self.s.audit("state_backend.status_changed", "state_backend", backend_id, {"status": status_value.value})
            return updated
        return self.s.mutate(op)


class _RunLogRepo:
    """No audit events. Appending is allowed for suspended tenants, like ``audit.append``, so workers can log."""
    TABLE = "run_logs"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def append(self, run_id: str, level: str, message: str,
               fields: dict[str, Any] | None = None) -> RunLogRecord | None:
        with self.s.data.lock:
            if self.s.get("runs", run_id, DeploymentRun) is None:
                return None
            seq = len(self.s.list(self.TABLE, RunLogRecord, lambda r: r.run_id == run_id)) + 1
            record = RunLogRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), run_id=run_id,
                                  seq=seq, level=level, message=message, fields=copy.deepcopy(fields or {}))
            self.s.put(self.TABLE, record)
            return record

    def list(self, run_id: str, after_seq: int = 0, limit: int | None = None) -> list[RunLogRecord]:
        rows = self.s.list(self.TABLE, RunLogRecord, lambda r: r.run_id == run_id and r.seq > after_seq)
        rows = sorted(rows, key=lambda r: r.seq)
        return rows if limit is None else rows[:max(limit, 0)]


class _GovernanceProfileRepo:
    TABLE = "governance_profiles"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, environment_id: str | None, **fields: Any) -> GovernanceProfileRecord | None:
        unknown = set(fields) - PROFILE_FIELDS
        if unknown:
            raise ValueError(f"fields not settable: {sorted(unknown)}")

        def op() -> GovernanceProfileRecord | None:
            if environment_id is not None and self.s.get("environments", environment_id, Environment) is None:
                return None
            existing = self.get(environment_id)
            base = existing.model_dump() if existing else {
                "id": _new_id(), "tenant_id": self.s.tenant_id, "created_at": _now(), "environment_id": environment_id}
            record = GovernanceProfileRecord.model_validate({**base, **copy.deepcopy(fields), "updated_at": _now()})
            self.s.put(self.TABLE, record)
            self.s.audit("governance_profile.set", "governance_profile", record.id,
                         {"environment_id": environment_id, "fields": sorted(fields)})
            return record
        return self.s.mutate(op)

    def get(self, environment_id: str | None) -> GovernanceProfileRecord | None:
        return next((p for p in self.list() if p.environment_id == environment_id), None)

    def list(self) -> list[GovernanceProfileRecord]:
        return self.s.list(self.TABLE, GovernanceProfileRecord)


class _PromotionPathRepo:
    TABLE = "promotion_paths"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, project_id: str, ordered_environment_ids: list[str]) -> PromotionPathRecord | None:
        def op() -> PromotionPathRecord | None:
            if self.s.get("projects", project_id, Project) is None:
                return None
            if any(self.s.get("environments", e, Environment) is None for e in ordered_environment_ids):
                return None
            existing = self.get(project_id)
            record = PromotionPathRecord(id=existing.id if existing else _new_id(), tenant_id=self.s.tenant_id,
                                         created_at=existing.created_at if existing else _now(),
                                         project_id=project_id, ordered_environment_ids=list(ordered_environment_ids),
                                         updated_at=_now())
            self.s.put(self.TABLE, record)
            self.s.audit("promotion_path.set", "promotion_path", record.id,
                         {"project_id": project_id, "environments": len(record.ordered_environment_ids)})
            return record
        return self.s.mutate(op)

    def get(self, project_id: str) -> PromotionPathRecord | None:
        return next((p for p in self.s.list(self.TABLE, PromotionPathRecord) if p.project_id == project_id), None)


class _ChangeRequestRepo:
    TABLE = "change_requests"
    UPDATABLE = CHANGE_REQUEST_UPDATABLE

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_id: str, plan_run_id: str, blueprint_version: int, details: dict[str, Any],
               kind: ChangeRequestKind = ChangeRequestKind.standard,
               ticket_ref: str | None = None) -> ChangeRequestRecord | None:
        def op() -> ChangeRequestRecord | None:
            env = self.s.get("environments", environment_id, Environment)
            run = self.s.get("runs", plan_run_id, DeploymentRun)
            if env is None or run is None:
                return None
            now = _now()
            record = ChangeRequestRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now, updated_at=now,
                                         environment_id=environment_id, project_id=env.project_id, kind=kind,
                                         blueprint_version=blueprint_version, plan_run_id=plan_run_id,
                                         ticket_ref=ticket_ref, requested_by=self.s.ctx.user_id,
                                         details=copy.deepcopy(details))
            self.s.put(self.TABLE, record)
            self.s.audit("change_request.created", "change_request", record.id,
                         {"environment_id": environment_id, "plan_run_id": plan_run_id, "kind": kind.value})
            return record
        return self.s.mutate(op)

    def get(self, change_request_id: str) -> ChangeRequestRecord | None:
        return self.s.get(self.TABLE, change_request_id, ChangeRequestRecord)

    def list(self, environment_id: str | None = None, plan_run_id: str | None = None) -> list[ChangeRequestRecord]:
        def match(c: ChangeRequestRecord) -> bool:
            return ((environment_id is None or c.environment_id == environment_id)
                    and (plan_run_id is None or c.plan_run_id == plan_run_id))
        return self.s.list(self.TABLE, ChangeRequestRecord, match)

    def _open(self, change_request_id: str) -> ChangeRequestRecord | None:
        record = self.get(change_request_id)
        if record is not None and record.state in TERMINAL_CHANGE_REQUEST_STATES:
            raise ImmutableRecordError("terminal change requests are immutable")
        return record

    def update(self, change_request_id: str, **changes: Any) -> ChangeRequestRecord | None:
        unknown = set(changes) - self.UPDATABLE
        if unknown:
            raise ValueError(f"fields not updatable: {sorted(unknown)}")

        def op() -> ChangeRequestRecord | None:
            record = self._open(change_request_id)
            if record is None:
                return None
            if changes.get("apply_run_id") is not None and self.s.get("runs", changes["apply_run_id"],
                                                                      DeploymentRun) is None:
                return None
            updated = record.model_copy(update={**changes, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("change_request.updated", "change_request", change_request_id, {"fields": sorted(changes)})
            return updated
        return self.s.mutate(op)

    def accept_break_glass(self, change_request_id: str, reason: str) -> tuple[ChangeRequestRecord, ReviewTask] | None:
        if not reason.strip():
            raise ValueError("break-glass reason must not be blank")

        def op() -> tuple[ChangeRequestRecord, ReviewTask] | None:
            record = self._open(change_request_id)
            if record is None:
                return None
            updated = record.model_copy(update={"kind": ChangeRequestKind.break_glass, "reason": reason,
                                                "break_glass_approved_by": self.s.ctx.user_id,
                                                "updated_at": _now()})
            task = ReviewTask(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                              change_request_id=change_request_id)
            self.s.put(self.TABLE, updated)
            self.s.put("review_tasks", task)
            self.s.audit("break_glass", "change_request", change_request_id,
                         {"reason": reason, "review_task_id": task.id})
            return updated, task
        return self.s.mutate(op)

    def close(self, change_request_id: str, state: ChangeRequestState, evidence_ref: str | None,
              evidence_checksum: str | None) -> ChangeRequestRecord | None:
        if state not in TERMINAL_CHANGE_REQUEST_STATES:
            raise ValueError("close needs a terminal state")

        def op() -> ChangeRequestRecord | None:
            record = self._open(change_request_id)
            if record is None:
                return None
            updated = record.model_copy(update={"state": state, "evidence_ref": evidence_ref,
                                                "evidence_checksum": evidence_checksum, "updated_at": _now()})
            self.s.put(self.TABLE, updated)
            self.s.audit("change_request.closed", "change_request", change_request_id, {"state": state.value})
            return updated
        return self.s.mutate(op)


class _ReviewTaskRepo:
    TABLE = "review_tasks"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, assignee: str | None = None) -> ReviewTask | None:
        def op() -> ReviewTask | None:
            if self.s.get("change_requests", change_request_id, ChangeRequestRecord) is None:
                return None
            task = ReviewTask(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                              change_request_id=change_request_id, assignee=assignee)
            self.s.put(self.TABLE, task)
            self.s.audit("review_task.created", "review_task", task.id, {"change_request_id": change_request_id})
            return task
        return self.s.mutate(op)

    def get(self, task_id: str) -> ReviewTask | None:
        return self.s.get(self.TABLE, task_id, ReviewTask)

    def list(self, change_request_id: str | None = None) -> list[ReviewTask]:
        return self.s.list(self.TABLE, ReviewTask,
                           lambda t: change_request_id is None or t.change_request_id == change_request_id)

    def set_state(self, task_id: str, state: Literal["open", "done", "overdue"]) -> ReviewTask | None:
        def op() -> ReviewTask | None:
            task = self.get(task_id)
            if task is None:
                return None
            updated = task.model_copy(update={"state": state})
            self.s.put(self.TABLE, updated)
            self.s.audit("review_task.state_changed", "review_task", task_id, {"state": state})
            return updated
        return self.s.mutate(op)

    def set_ticket_ref(self, task_id: str, ticket_ref: str) -> ReviewTask | None:
        def op() -> ReviewTask | None:
            task = self.get(task_id)
            if task is None:
                return None
            updated = task.model_copy(update={"ticket_ref": ticket_ref})
            self.s.put(self.TABLE, updated)
            self.s.audit("review_task.ticket_set", "review_task", task_id, {"ticket_ref": ticket_ref})
            return updated
        return self.s.mutate(op)


class _FreezeRepo:
    TABLE = "freezes"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_ids: list[str], start: datetime, end: datetime,
               reason: str) -> FreezeRecord | None:
        def op() -> FreezeRecord | None:
            if any(self.s.get("environments", e, Environment) is None for e in environment_ids):
                return None
            freeze = FreezeRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                  environment_ids=list(environment_ids), start=start, end=end, reason=reason)
            self.s.put(self.TABLE, freeze)
            self.s.audit("freeze.created", "freeze", freeze.id, {"environment_ids": list(environment_ids)})
            return freeze
        return self.s.mutate(op)

    def list(self) -> list[FreezeRecord]:
        return self.s.list(self.TABLE, FreezeRecord)


class _IntegrationRepo:
    TABLE = "integrations"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def put(self, kind: str, config: dict[str, Any], secret_ref: SecretRef) -> IntegrationRecord:
        if secret_ref.scope != self.s.tenant_id:
            raise StoreError("secret reference scope does not match tenant")

        def op() -> IntegrationRecord:
            existing = self.get(kind)
            record = IntegrationRecord(id=existing.id if existing else _new_id(), tenant_id=self.s.tenant_id,
                                       created_at=existing.created_at if existing else _now(), kind=kind,
                                       config=copy.deepcopy(config), secret_ref=secret_ref, updated_at=_now())
            self.s.put(self.TABLE, record)
            self.s.audit("integration.put", "integration", record.id, {"kind": kind})
            return record
        return self.s.mutate(op)

    def get(self, kind: str) -> IntegrationRecord | None:
        return next((i for i in self.list() if i.kind == kind), None)

    def list(self) -> list[IntegrationRecord]:
        return self.s.list(self.TABLE, IntegrationRecord)


class _PackageRepo:
    TABLE = "packages"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, content: dict[str, Any], checksum: str,
               expected_version: int | None = None) -> ImplementationPackageRecord | None:
        def op() -> ImplementationPackageRecord | None:
            if self.s.get("change_requests", change_request_id, ChangeRequestRecord) is None:
                return None
            latest = self.latest(change_request_id)
            if expected_version is not None and expected_version != ((latest.version + 1) if latest else 1):
                raise ConflictError("package version changed")
            record = ImplementationPackageRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                                 change_request_id=change_request_id,
                                                 version=(latest.version + 1) if latest else 1,
                                                 content=copy.deepcopy(content), checksum=checksum)
            self.s.put(self.TABLE, record)
            self.s.audit("package.created", "implementation_package", record.id,
                         {"change_request_id": change_request_id, "version": record.version})
            return record
        return self.s.mutate(op)

    def get(self, package_id: str) -> ImplementationPackageRecord | None:
        return self.s.get(self.TABLE, package_id, ImplementationPackageRecord)

    def list(self, change_request_id: str) -> list[ImplementationPackageRecord]:
        rows = self.s.list(self.TABLE, ImplementationPackageRecord, lambda p: p.change_request_id == change_request_id)
        return sorted(rows, key=lambda p: p.version)

    def latest(self, change_request_id: str) -> ImplementationPackageRecord | None:
        rows = self.list(change_request_id)
        return rows[-1] if rows else None

    def set_ticket_ref(self, package_id: str, ticket_ref: str) -> ImplementationPackageRecord | None:
        def op() -> ImplementationPackageRecord | None:
            record = self.get(package_id)
            if record is None:
                return None
            updated = record.model_copy(update={"ticket_ref": ticket_ref})
            self.s.put(self.TABLE, updated)
            self.s.audit("package.ticket_set", "implementation_package", package_id, {"ticket_ref": ticket_ref})
            return updated
        return self.s.mutate(op)


class _EvidenceRepo:
    TABLE = "evidence"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, change_request_id: str, content: dict[str, Any], checksum: str) -> EvidenceBundleRecord | None:
        def op() -> EvidenceBundleRecord | None:
            if self.s.get("change_requests", change_request_id, ChangeRequestRecord) is None:
                return None
            if self.get_for(change_request_id) is not None:
                raise ConflictError("change request already has an evidence bundle")
            record = EvidenceBundleRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(),
                                          change_request_id=change_request_id, content=copy.deepcopy(content),
                                          checksum=checksum)
            self.s.put(self.TABLE, record)
            self.s.audit("evidence.created", "evidence_bundle", record.id, {"change_request_id": change_request_id})
            return record
        return self.s.mutate(op)

    def get_for(self, change_request_id: str) -> EvidenceBundleRecord | None:
        return next((e for e in self.s.list(self.TABLE, EvidenceBundleRecord)
                     if e.change_request_id == change_request_id), None)


class _DriftFindingRepo:
    TABLE = "drift_findings"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def create(self, environment_id: str, summary: dict[str, Any], run_id: str | None = None,
               incident_id: str | None = None) -> DriftFindingRecord | None:
        def op() -> DriftFindingRecord | None:
            if self.s.get("environments", environment_id, Environment) is None:
                return None
            if run_id is not None and self.s.get("runs", run_id, DeploymentRun) is None:
                return None
            if incident_id is not None and self.s.get("incidents", incident_id, Incident) is None:
                return None
            now = _now()
            record = DriftFindingRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=now,
                                        environment_id=environment_id, run_id=run_id,
                                        summary=copy.deepcopy(summary), detected_at=now, incident_id=incident_id)
            self.s.put(self.TABLE, record)
            self.s.audit("drift_finding.created", "drift_finding", record.id, {"environment_id": environment_id})
            return record
        return self.s.mutate(op)

    def list(self, environment_id: str | None = None) -> list[DriftFindingRecord]:
        return self.s.list(self.TABLE, DriftFindingRecord,
                           lambda d: environment_id is None or d.environment_id == environment_id)


class _AuditRepo:
    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def append(self, action: str, resource_type: str, resource_id: str,
               metadata: dict[str, Any] | None = None) -> AuditEvent:
        # Audit writes are allowed for suspended tenants so that rejected attempts can still be recorded.
        with self.s.data.lock:
            return self.s.audit(action, resource_type, resource_id, metadata)

    def list(self, resource_type: str | None = None, resource_id: str | None = None) -> list[AuditEvent]:
        with self.s.data.lock:
            events = list(self.s.data.audit.get(self.s.tenant_id, []))
        return [e for e in events if (resource_type is None or e.resource_type == resource_type)
                and (resource_id is None or e.resource_id == resource_id)]

    def first_broken_link(self) -> int | None:
        with self.s.data.lock:
            return first_broken_link(self.s.data.audit.get(self.s.tenant_id, []))


class _UsageRepo:
    TABLE = "usage"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def record(self, kind: str, quantity: float, resource_id: str | None = None) -> UsageRecord:
        def op() -> UsageRecord:
            rec = UsageRecord(id=_new_id(), tenant_id=self.s.tenant_id, created_at=_now(), kind=kind,
                              quantity=quantity, resource_id=resource_id)
            self.s.put(self.TABLE, rec)
            self.s.audit("usage.recorded", "usage_record", rec.id, {"kind": kind, "quantity": quantity})
            return rec
        return self.s.mutate(op)

    def list(self, kind: str | None = None) -> list[UsageRecord]:
        return self.s.list(self.TABLE, UsageRecord, lambda u: kind is None or u.kind == kind)


class _QuotaRepo:
    TABLE = "quotas"

    def __init__(self, scope: _Scope) -> None:
        self.s = scope

    def set(self, name: str, limit: int) -> Quota:
        def op() -> Quota:
            existing = self.get(name)
            quota = Quota(id=existing.id if existing else _new_id(), tenant_id=self.s.tenant_id,
                          created_at=existing.created_at if existing else _now(), name=name, limit=limit)
            self.s.put(self.TABLE, quota)
            self.s.audit("quota.set", "quota", quota.id, {"name": name, "limit": limit})
            return quota
        return self.s.mutate(op)

    def get(self, name: str) -> Quota | None:
        return next((q for q in self.list() if q.name == name), None)

    def list(self) -> list[Quota]:
        return self.s.list(self.TABLE, Quota)


class InMemoryTenantRepository:
    def __init__(self, data: _Data, ctx: TenantContext) -> None:
        scope = _Scope(data, ctx)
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
    def __init__(self, data: _Data) -> None:
        self.d = data

    def create(self, name: str, settings: dict[str, Any] | None = None, tenant_id: str | None = None) -> Tenant:
        with self.d.lock:
            tid = tenant_id or _new_id()
            if tid in self.d.tenants:
                raise ConflictError("tenant already exists")
            tenant = Tenant(id=tid, created_at=_now(), name=name, settings=settings or {})
            self.d.tenants[tid] = tenant
            return tenant

    def get(self, tenant_id: str) -> Tenant | None:
        return self.d.tenants.get(tenant_id)

    def list(self) -> list[Tenant]:
        return sorted(self.d.tenants.values(), key=lambda t: (t.created_at, t.id))

    def set_status(self, tenant_id: str, status: TenantStatus) -> Tenant | None:
        with self.d.lock:
            tenant = self.d.tenants.get(tenant_id)
            if tenant is None:
                return None
            updated = tenant.model_copy(update={"status": status})
            self.d.tenants[tenant_id] = updated
            return updated


class _UserAdminRepo:
    def __init__(self, data: _Data) -> None:
        self.d = data

    def create(self, email: str, display_name: str = "", idp_subject: str | None = None) -> User:
        with self.d.lock:
            if any(u.email == email for u in self.d.users.values()):
                raise ConflictError("user already exists")
            user = User(id=_new_id(), created_at=_now(), email=email, display_name=display_name,
                        idp_subject=idp_subject)
            self.d.users[user.id] = user
            return user

    def get(self, user_id: str) -> User | None:
        return self.d.users.get(user_id)

    def get_by_subject(self, idp_subject: str) -> User | None:
        return next((u for u in self.d.users.values() if u.idp_subject == idp_subject), None) if idp_subject else None

    def add_membership(self, tenant_id: str, user_id: str, role: Role) -> Membership:
        with self.d.lock:
            if tenant_id not in self.d.tenants or user_id not in self.d.users:
                raise StoreError("unknown tenant or user")
            if any(m.tenant_id == tenant_id and m.user_id == user_id for m in self.d.memberships.values()):
                raise ConflictError("membership already exists")
            membership = Membership(id=_new_id(), tenant_id=tenant_id, created_at=_now(), user_id=user_id, role=role)
            self.d.memberships[membership.id] = membership
            return membership

    def memberships(self, user_id: str) -> list[Membership]:
        return [m for m in self.d.memberships.values() if m.user_id == user_id]


class InMemoryPlatformRepository:
    def __init__(self, data: _Data) -> None:
        self.tenants = _TenantAdminRepo(data)
        self.users = _UserAdminRepo(data)
        self.dataobs_registrations = _PlatformDataObsRegistrations(data)
        self.realms = _PlatformRealmRepo(data)
        self.signing_keys = _SigningKeyRepo(data)


class InMemoryRepository:
    """Repository whose state lives in process memory."""

    def __init__(self) -> None:
        self._data = _Data()
        self.platform = InMemoryPlatformRepository(self._data)

    def for_tenant(self, ctx: TenantContext) -> InMemoryTenantRepository:
        return InMemoryTenantRepository(self._data, ctx)
