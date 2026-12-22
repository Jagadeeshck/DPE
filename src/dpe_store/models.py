"""Domain models persisted by the repository layer (docs/contracts/repository.md).

Every tenant-owned model carries exactly one ``tenant_id``. Secrets are stored only as ``SecretRef``.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from dpe.tenancy import ActorType, Role, TenantStatus


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    created_at: datetime


class TenantRecord(_Record):
    tenant_id: str


# Platform-level records ------------------------------------------------------------------------------------


class Tenant(_Record):
    name: str
    status: TenantStatus = TenantStatus.active
    settings: dict[str, Any] = Field(default_factory=dict)


class User(_Record):
    email: str
    display_name: str = ""
    idp_subject: str | None = None


class Membership(TenantRecord):
    user_id: str
    role: Role


# Tenant-owned records --------------------------------------------------------------------------------------


class SecretRef(BaseModel):
    """Pointer to secret material. Has no field for a value, and rejects unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    backend: Literal["aws-secretsmanager", "gcp-secretmanager", "azure-keyvault", "env"]
    name: str = Field(min_length=1, max_length=512)
    scope: str = Field(min_length=1, description="Tenant id that owns the secret")


class Workspace(TenantRecord):
    name: str
    description: str = ""
    owner: str | None = None


class Project(TenantRecord):
    workspace_id: str | None = None
    name: str
    description: str = ""
    provider_id: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    updated_at: datetime


class EnvironmentType(str, Enum):
    development = "development"
    test = "test"
    staging = "staging"
    production = "production"


class Environment(TenantRecord):
    project_id: str
    name: str
    type: EnvironmentType = EnvironmentType.development
    region: str | None = None
    account_id: str | None = None
    policy_profile: str | None = None


class Blueprint(TenantRecord):
    project_id: str
    environment_id: str
    version: int = Field(ge=1)
    components: list[dict[str, Any]] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    created_by: str


class RunAction(str, Enum):
    plan = "plan"
    apply = "apply"
    destroy = "destroy"


class RunStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    interrupted = "interrupted"
    needs_review = "needs_review"


TERMINAL_RUN_STATUSES = frozenset({RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled})

RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.queued: frozenset({RunStatus.running, RunStatus.cancelled, RunStatus.failed}),
    RunStatus.running: frozenset({RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled, RunStatus.interrupted}),
    RunStatus.interrupted: frozenset({RunStatus.queued, RunStatus.needs_review, RunStatus.failed}),
    RunStatus.needs_review: frozenset({RunStatus.succeeded, RunStatus.failed}),
    RunStatus.succeeded: frozenset(),
    RunStatus.failed: frozenset(),
    RunStatus.cancelled: frozenset(),
}


class DeploymentRun(TenantRecord):
    project_id: str
    environment_id: str
    blueprint_id: str
    blueprint_version: int
    action: RunAction
    status: RunStatus = RunStatus.queued
    plan_run_id: str | None = None
    incident_id: str | None = None
    attempts: int = 0
    requested_by: str
    outputs: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    updated_at: datetime


class ApprovalType(str, Enum):
    apply = "apply"
    destroy = "destroy"


class ApprovalDecision(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class Approval(TenantRecord):
    run_id: str
    type: ApprovalType
    decision: ApprovalDecision = ApprovalDecision.pending
    approver: str | None = None
    comment: str = ""
    decided_at: datetime | None = None


class ConnectionStatus(str, Enum):
    pending = "pending"
    active = "active"
    failed = "failed"


class Connection(TenantRecord):
    provider_id: str
    name: str
    secret_ref: SecretRef
    metadata: dict[str, str] = Field(default_factory=dict)
    status: ConnectionStatus = ConnectionStatus.pending
    verified_at: datetime | None = None


class TenantAccount(TenantRecord):
    provider_id: str
    external_id: str
    connection_id: str
    status: ConnectionStatus = ConnectionStatus.pending
    verified_at: datetime | None = None


class StateBackendStrategy(str, Enum):
    tenant_account = "tenant_account"
    tfc_workspace = "tfc_workspace"
    platform_managed = "platform_managed"


class StateBackendStatus(str, Enum):
    pending = "pending"
    active = "active"
    failed = "failed"


class StateBackendRecord(TenantRecord):
    """Where an environment's Terraform state lives. ``config`` holds no secrets (bucket, table, workspace id)."""
    environment_id: str
    account_id: str
    strategy: StateBackendStrategy
    config: dict[str, Any] = Field(default_factory=dict)
    status: StateBackendStatus = StateBackendStatus.pending
    verified_at: datetime | None = None


class RunLogRecord(TenantRecord):
    """One redacted log line of a deployment run. ``seq`` starts at 1 and increases by one per run."""
    run_id: str
    seq: int = Field(ge=1)
    level: Literal["debug", "info", "warning", "error"]
    message: str
    fields: dict[str, Any] = Field(default_factory=dict)


class IncidentState(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    cleared = "cleared"


class Incident(TenantRecord):
    resource_id: str | None = None
    severity: Literal["low", "medium", "high", "critical"]
    title: str
    state: IncidentState = IncidentState.open
    source_ref: str | None = None
    cleared_at: datetime | None = None
    environment_id: str | None = None


class AgentTaskRecord(TenantRecord):
    """Stored agent call. ``input`` and ``output`` are already redacted by the agent layer."""

    agent_type: str
    input: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "succeeded", "failed"] = "pending"
    output: dict[str, Any] | None = None
    fallback: bool = False
    error: str | None = None
    completed_at: datetime | None = None


class UsageRecord(TenantRecord):
    kind: str
    quantity: float = Field(ge=0)
    resource_id: str | None = None


class Quota(TenantRecord):
    name: str
    limit: int = Field(ge=0)


class AuditEvent(TenantRecord):
    seq: int = Field(ge=1)
    actor_type: ActorType
    actor_id: str
    action: str
    resource_type: str
    resource_id: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str
    hash: str
