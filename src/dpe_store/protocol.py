"""Repository protocols (docs/contracts/repository.md, version 1.6.0).

Rules every implementation follows:

- A ``TenantRepository`` is bound to one ``TenantContext``. Every read and write is filtered by its tenant.
- Reading, updating or transitioning a record of another tenant returns ``None``, exactly like a missing id.
- Every mutation appends one audit event in the same unit of work, with the actor taken from the context.
  The one exception is ``agent_tasks``, whose events are appended by ``AgentService``.
- Blueprints are never updated; terminal runs are never changed; audit is append and read only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store.models import (
    AgentTaskRecord,
    Approval,
    ApprovalDecision,
    ApprovalType,
    AuditEvent,
    Blueprint,
    ChangeRequestKind,
    ChangeRequestRecord,
    ChangeRequestState,
    DriftFindingRecord,
    EvidenceBundleRecord,
    FreezeRecord,
    GovernanceProfileRecord,
    ImplementationPackageRecord,
    IntegrationRecord,
    PromotionPathRecord,
    ReviewTask,
    Connection,
    ConnectionStatus,
    DeploymentRun,
    Environment,
    EnvironmentType,
    Incident,
    IncidentState,
    Membership,
    Project,
    Quota,
    RunAction,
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
from dpe_store.protocol_ext import (
    AccessGrantRepo,
    AccessNoticeRepo,
    AccessRequestRepo,
    ConnectorIntegrationRepo,
    ConnectorPluginRepo,
    DataObsRegistrationRepo,
    LocalUserRepo,
    NotificationChannelRepo,
    PlatformDataObsRegistrationRepo,
    PlatformRealmRepo,
    PlatformResourceRepo,
    RealmRepo,
    RemediationRepo,
    RoleMappingRepo,
    SreRepo,
    SessionRepo,
    SigningKeyRepo,
    TriageRepo,
    WebhookThrottleRepo,
)


class StoreError(Exception):
    """Base class for repository rule violations."""


class ImmutableRecordError(StoreError):
    """Raised when a change targets a record that must not change (terminal run, decided approval)."""


class InvalidTransitionError(StoreError):
    """Raised when a run state transition is not allowed by the deployment lifecycle."""


class ConflictError(StoreError):
    """Raised when a uniqueness rule would be broken."""


class UnknownTenantError(StoreError):
    """Raised by ``PostgresRepository`` when a context names a tenant that does not exist (foreign key violation)."""


class QuotaExceededError(StoreError):
    """Raised by a ``create(..., enforce_quota=True)`` call when the tenant is at its quota for that resource."""

    def __init__(self, name: str, limit: int) -> None:
        super().__init__(f"quota {name} exceeded (limit {limit})")
        self.name = name
        self.limit = limit


class TenantRepo(Protocol):
    def create(self, name: str, settings: dict[str, Any] | None = None) -> Tenant: ...

    def get(self, tenant_id: str) -> Tenant | None: ...

    def list(self) -> list[Tenant]: ...

    def set_status(self, tenant_id: str, status: TenantStatus) -> Tenant | None: ...


class UserRepo(Protocol):
    def create(self, email: str, display_name: str = "", idp_subject: str | None = None) -> User: ...

    def get(self, user_id: str) -> User | None: ...

    def get_by_subject(self, idp_subject: str) -> User | None: ...

    def add_membership(self, tenant_id: str, user_id: str, role: Role) -> Membership: ...

    def memberships(self, user_id: str) -> list[Membership]: ...


class PlatformRepository(Protocol):
    """Platform-administration access. Used only by platform admin routes and authenticators."""

    tenants: TenantRepo
    users: UserRepo
    dataobs_registrations: PlatformDataObsRegistrationRepo   # added in 1.5.0
    realms: PlatformRealmRepo                                # added in 1.9.0
    signing_keys: SigningKeyRepo                             # added in 1.9.0


class WorkspaceRepo(Protocol):
    def create(self, name: str, description: str = "", owner: str | None = None) -> Workspace: ...

    def get(self, workspace_id: str) -> Workspace | None: ...

    def list(self) -> list[Workspace]: ...
    def update(self, workspace_id: str, **changes: Any) -> Workspace | None: ...
    def delete(self, workspace_id: str) -> bool: ...


class ProjectRepo(Protocol):
    def create(self, name: str, description: str = "", workspace_id: str | None = None,
               provider_id: str | None = None, labels: dict[str, str] | None = None,
               *, enforce_quota: bool = False) -> Project: ...

    def get(self, project_id: str) -> Project | None: ...

    def list(self, workspace_id: str | None = None) -> list[Project]: ...

    def update(self, project_id: str, **changes: Any) -> Project | None: ...

    def delete(self, project_id: str) -> bool: ...

    def count(self) -> int: ...


class EnvironmentRepo(Protocol):
    def create(self, project_id: str, name: str, type: EnvironmentType = EnvironmentType.development,
               region: str | None = None, account_id: str | None = None,
               *, enforce_quota: bool = False) -> Environment | None: ...

    def get(self, environment_id: str) -> Environment | None: ...

    def list(self, project_id: str | None = None) -> list[Environment]: ...

    def update(self, environment_id: str, **changes: Any) -> Environment | None: ...
    def delete(self, environment_id: str) -> bool: ...
    def bind_account(self, environment_id: str, account_id: str) -> Environment | None: ...


class BlueprintRepo(Protocol):
    def create_version(self, project_id: str, environment_id: str, components: list[dict[str, Any]],
                       constraints: dict[str, Any] | None = None) -> Blueprint | None: ...

    def get(self, blueprint_id: str) -> Blueprint | None: ...

    def get_version(self, environment_id: str, version: int) -> Blueprint | None: ...

    def latest(self, environment_id: str) -> Blueprint | None: ...

    def versions(self, environment_id: str) -> list[Blueprint]: ...


class RunRepo(Protocol):
    def create(self, blueprint_id: str, action: RunAction, plan_run_id: str | None = None,
               incident_id: str | None = None, *, enforce_quota: bool = False) -> DeploymentRun | None: ...

    def get(self, run_id: str) -> DeploymentRun | None: ...

    def list(self, environment_id: str | None = None, status: RunStatus | None = None) -> list[DeploymentRun]: ...

    def transition(self, run_id: str, status: RunStatus, error: str | None = None,
                   outputs: dict[str, Any] | None = None) -> DeploymentRun | None: ...

    def update(self, run_id: str, **changes: Any) -> DeploymentRun | None: ...


class ApprovalRepo(Protocol):
    def create(self, run_id: str, type: ApprovalType) -> Approval | None: ...

    def get(self, approval_id: str) -> Approval | None: ...

    def list(self, run_id: str | None = None) -> list[Approval]: ...

    def decide(self, approval_id: str, decision: ApprovalDecision, comment: str = "") -> Approval | None: ...


class ConnectionRepo(Protocol):
    def create(self, provider_id: str, name: str, secret_ref: SecretRef,
               metadata: dict[str, str] | None = None) -> Connection: ...

    def get(self, connection_id: str) -> Connection | None: ...

    def list(self) -> list[Connection]: ...

    def set_status(self, connection_id: str, status: ConnectionStatus) -> Connection | None: ...


class AccountRepo(Protocol):
    def create(self, provider_id: str, external_id: str, connection_id: str) -> TenantAccount | None: ...

    def get(self, account_id: str) -> TenantAccount | None: ...

    def list(self) -> list[TenantAccount]: ...

    def set_status(self, account_id: str, status: ConnectionStatus) -> TenantAccount | None: ...


class IncidentRepo(Protocol):
    def create(self, severity: str, title: str, resource_id: str | None = None,
               source_ref: str | None = None, environment_id: str | None = None) -> Incident: ...

    def get(self, incident_id: str) -> Incident | None: ...

    def list(self, state: IncidentState | None = None) -> list[Incident]: ...

    def set_state(self, incident_id: str, state: IncidentState) -> Incident | None: ...
    def get_by_source_ref(self, source_ref: str) -> Incident | None: ...
    def create_or_get(self, severity: str, title: str, resource_id: str | None = None,
                      source_ref: str | None = None, environment_id: str | None = None) -> tuple[Incident, bool]: ...


class AgentTaskRepo(Protocol):
    """Agent call records. Mutations append no audit event: ``AgentService`` appends ``agent.run.*`` events for
    the same resource id (agent-protocol.md invariant 5). Updatable: status, output, fallback, error, completed_at."""
    def create(self, agent_type: str, input: dict[str, Any]) -> AgentTaskRecord: ...
    def get(self, task_id: str) -> AgentTaskRecord | None: ...
    def list(self, agent_type: str | None = None) -> list[AgentTaskRecord]: ...
    def update(self, task_id: str, **changes: Any) -> AgentTaskRecord | None: ...


class StateBackendRepo(Protocol):
    """``create`` returns None for a missing or other-tenant environment, raises ``ConflictError`` when the environment
    has no bound account or already has a backend, and ``ValueError`` when ``config`` holds a sensitive key.
    Mutations append ``state_backend.created`` and ``state_backend.status_changed``."""
    def create(self, environment_id: str, strategy: StateBackendStrategy,
               config: dict[str, Any] | None = None) -> StateBackendRecord | None: ...

    def replace(self, environment_id: str, strategy: StateBackendStrategy,
                config: dict[str, Any] | None = None) -> StateBackendRecord | None:
        """Change the strategy and config of the environment's one backend in place (the id stays, there is one
        backend per environment). The status goes back to ``pending`` and ``verified_at`` is cleared. None for a
        missing or other-tenant environment; ``ConflictError`` when there is no backend. Appends
        ``state_backend.replaced``."""
        ...
    def get(self, backend_id: str) -> StateBackendRecord | None: ...
    def get_for_environment(self, environment_id: str) -> StateBackendRecord | None: ...
    def list(self) -> list[StateBackendRecord]: ...
    def set_status(self, backend_id: str, status: StateBackendStatus,
                   verified_at: datetime | None = None) -> StateBackendRecord | None: ...


class RunLogRepo(Protocol):
    """Append and read only, no audit event. ``append`` is allowed for suspended tenants (workers still log) and
    returns None for a missing or other-tenant run. ``list`` is ordered by ``seq``."""
    def append(self, run_id: str, level: str, message: str,
               fields: dict[str, Any] | None = None) -> RunLogRecord | None: ...

    def list(self, run_id: str, after_seq: int = 0, limit: int | None = None) -> list[RunLogRecord]: ...


class GovernanceProfileRepo(Protocol):
    """``environment_id=None`` is the tenant default. ``set`` upserts and validates fields; unknown keys raise
    ``ValueError``; an environment of another tenant returns ``None``."""
    def set(self, environment_id: str | None, **fields: Any) -> GovernanceProfileRecord | None: ...
    def get(self, environment_id: str | None) -> GovernanceProfileRecord | None: ...
    def list(self) -> list[GovernanceProfileRecord]: ...


class PromotionPathRepo(Protocol):
    def set(self, project_id: str, ordered_environment_ids: list[str]) -> PromotionPathRecord | None: ...
    def get(self, project_id: str) -> PromotionPathRecord | None: ...


class ChangeRequestRepo(Protocol):
    """Terminal change requests (applied, failed, cancelled) are immutable: ``ImmutableRecordError``.
    Updatable: ticket_ref, apply_run_id."""
    def create(self, environment_id: str, plan_run_id: str, blueprint_version: int, details: dict[str, Any],
               kind: ChangeRequestKind = ChangeRequestKind.standard,
               ticket_ref: str | None = None) -> ChangeRequestRecord | None: ...

    def get(self, change_request_id: str) -> ChangeRequestRecord | None: ...
    def list(self, environment_id: str | None = None, plan_run_id: str | None = None) -> list[ChangeRequestRecord]: ...
    def update(self, change_request_id: str, **changes: Any) -> ChangeRequestRecord | None: ...

    def accept_break_glass(self, change_request_id: str, reason: str) -> tuple[ChangeRequestRecord, ReviewTask] | None:
        ...
    def close(self, change_request_id: str, state: ChangeRequestState, evidence_ref: str | None,
              evidence_checksum: str | None) -> ChangeRequestRecord | None: ...


class ReviewTaskRepo(Protocol):
    def create(self, change_request_id: str, assignee: str | None = None) -> ReviewTask | None: ...
    def get(self, task_id: str) -> ReviewTask | None: ...
    def list(self, change_request_id: str | None = None) -> list[ReviewTask]: ...
    def set_state(self, task_id: str, state: Literal["open", "done", "overdue"]) -> ReviewTask | None: ...

    def set_ticket_ref(self, task_id: str, ticket_ref: str) -> ReviewTask | None: ...


class FreezeRepo(Protocol):
    """Returns ``None`` when an environment id is not the tenant's. No update or delete."""
    def create(self, environment_ids: list[str], start: datetime, end: datetime,
               reason: str) -> FreezeRecord | None: ...

    def list(self) -> list[FreezeRecord]: ...


class IntegrationRepo(Protocol):
    """``put`` upserts by kind. A ``SecretRef`` scoped to another tenant raises ``StoreError``."""
    def put(self, kind: str, config: dict[str, Any], secret_ref: SecretRef) -> IntegrationRecord: ...
    def get(self, kind: str) -> IntegrationRecord | None: ...
    def list(self) -> list[IntegrationRecord]: ...


class PackageRepo(Protocol):
    """Versions increment per change request starting at 1.

    ``create`` with ``expected_version`` raises ``ConflictError`` when the version the store would assign differs,
    so a caller that put the version into the content can rebuild after a concurrent build.
    """
    def create(self, change_request_id: str, content: dict[str, Any], checksum: str,
               expected_version: int | None = None) -> ImplementationPackageRecord | None: ...

    def get(self, package_id: str) -> ImplementationPackageRecord | None: ...
    def latest(self, change_request_id: str) -> ImplementationPackageRecord | None: ...
    def list(self, change_request_id: str) -> list[ImplementationPackageRecord]: ...
    def set_ticket_ref(self, package_id: str, ticket_ref: str) -> ImplementationPackageRecord | None: ...


class EvidenceRepo(Protocol):
    """Immutable, one bundle per change request: a second ``create`` raises ``ConflictError``."""
    def create(self, change_request_id: str, content: dict[str, Any], checksum: str) -> EvidenceBundleRecord | None:
        ...

    def get_for(self, change_request_id: str) -> EvidenceBundleRecord | None: ...


class DriftFindingRepo(Protocol):
    def create(self, environment_id: str, summary: dict[str, Any], run_id: str | None = None,
               incident_id: str | None = None) -> DriftFindingRecord | None: ...

    def list(self, environment_id: str | None = None) -> list[DriftFindingRecord]: ...


class AuditRepo(Protocol):
    """Append and read only. There is deliberately no update or delete."""

    def append(self, action: str, resource_type: str, resource_id: str,
               metadata: dict[str, Any] | None = None) -> AuditEvent: ...

    def list(self, resource_type: str | None = None, resource_id: str | None = None) -> list[AuditEvent]: ...

    def first_broken_link(self) -> int | None: ...


class UsageRepo(Protocol):
    def record(self, kind: str, quantity: float, resource_id: str | None = None) -> UsageRecord: ...

    def list(self, kind: str | None = None) -> list[UsageRecord]: ...


class QuotaRepo(Protocol):
    def set(self, name: str, limit: int) -> Quota: ...

    def get(self, name: str) -> Quota | None: ...

    def list(self) -> list[Quota]: ...


class TenantRepository(Protocol):
    ctx: TenantContext
    workspaces: WorkspaceRepo
    projects: ProjectRepo
    environments: EnvironmentRepo
    blueprints: BlueprintRepo
    runs: RunRepo
    approvals: ApprovalRepo
    connections: ConnectionRepo
    accounts: AccountRepo
    incidents: IncidentRepo
    agent_tasks: AgentTaskRepo
    state_backends: StateBackendRepo
    run_logs: RunLogRepo
    governance_profiles: GovernanceProfileRepo
    promotion_paths: PromotionPathRepo
    change_requests: ChangeRequestRepo
    review_tasks: ReviewTaskRepo
    freezes: FreezeRepo
    integrations: IntegrationRepo
    packages: PackageRepo
    evidence: EvidenceRepo
    drift_findings: DriftFindingRepo
    audit: AuditRepo
    usage: UsageRepo
    quotas: QuotaRepo
    # Added in 1.5.0
    remediations: RemediationRepo
    notification_channels: NotificationChannelRepo
    dataobs_registrations: DataObsRegistrationRepo
    connector_integrations: ConnectorIntegrationRepo
    access_requests: AccessRequestRepo
    access_grants: AccessGrantRepo
    platform_resources: PlatformResourceRepo
    connector_plugins: ConnectorPluginRepo
    # Added in 1.7.0
    triage: TriageRepo
    access_notices: AccessNoticeRepo
    webhook_throttle: WebhookThrottleRepo
    realms: RealmRepo                    # added in 1.9.0
    role_mappings: RoleMappingRepo
    local_users: LocalUserRepo
    auth_sessions: SessionRepo
    sre: SreRepo                         # added in 1.11.0


class Repository(Protocol):
    platform: PlatformRepository

    def for_tenant(self, ctx: TenantContext) -> TenantRepository: ...
