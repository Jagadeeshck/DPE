"""Records added in repository contract 1.5.0: remediations, notification channels, DataObs registrations,
connector integrations, access requests and grants, platform resources and connector plugins.
Secrets appear only as ``SecretRef``. Every record except ``AccessApproval`` (stored inside its request) carries one
``tenant_id``.
"""
from __future__ import annotations
from datetime import datetime
from typing import Any, Literal, get_args
from pydantic import BaseModel, ConfigDict, Field
from dpe_store.models import SecretRef, TenantRecord
AccessModeName = Literal["read", "write"]
ApprovalKind = Literal["tenant_approver", "data_owner"]
AccessRequestState = Literal["submitted", "policy_checked", "pending_approval", "approved", "rejected", "granting",
                             "active", "failed", "review_due", "expired", "revoked"]


AccessGrantState = Literal["active", "review_due", "expired", "revoked"]
ACCESS_REQUEST_STATES = frozenset(get_args(AccessRequestState))
ACCESS_GRANT_STATES = frozenset(get_args(AccessGrantState))
ACCESS_REQUEST_TRANSITIONS: dict[str, frozenset[str]] = {
    "submitted": frozenset({"policy_checked"}),
    "policy_checked": frozenset({"pending_approval"}),
    "pending_approval": frozenset({"approved", "rejected"}),
    "approved": frozenset({"granting"}),
    "granting": frozenset({"active", "failed", "approved"}),
    "active": frozenset({"review_due", "expired", "revoked"}),
    "review_due": frozenset({"active", "revoked", "expired"}),
    "rejected": frozenset(),
    "failed": frozenset(),
    "expired": frozenset(),
    "revoked": frozenset(),
}
ACCESS_GRANT_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"review_due", "expired", "revoked"}),
    "review_due": frozenset({"active", "revoked", "expired"}),
    "expired": frozenset(),
    "revoked": frozenset(),
}


class Remediation(TenantRecord):
    """A stored remediation proposal. Selecting it creates a plan run; nothing is applied here."""
    incident_id: str
    action_id: str
    environment_id: str
    base_blueprint_version: int = Field(ge=1)
    summary: str
    blueprint_diff: dict[str, Any] = Field(default_factory=dict)
    impact: str = ""
    risk: Literal["low", "medium", "high"] = "medium"
    state: Literal["proposed", "selected"] = "proposed"
    run_id: str | None = None
    blueprint_id: str | None = None
    selected_by: str | None = None
    selected_at: datetime | None = None
    outcome: Literal["cleared", "not_cleared"] | None = None


class NotificationChannel(TenantRecord):
    kind: Literal["webhook", "slack", "email", "pagerduty"]
    name: str
    secret_ref: SecretRef
    config: dict[str, Any] = Field(default_factory=dict)
    events: list[str] = Field(default_factory=list)


class DataObsRegistration(TenantRecord):
    """Webhook registration. ``secret_ref`` points at the HMAC key; the key itself is never stored."""
    secret_ref: SecretRef
    updated_at: datetime


class ConnectorIntegration(TenantRecord):
    """Per-tenant admin credential reference and non-secret settings for one external platform."""
    platform_id: str
    admin_ref: SecretRef
    config: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime


class AccessApproval(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    approver: str
    kind: ApprovalKind
    decision: Literal["approved", "rejected"]
    comment: str = ""
    decided_at: datetime


class AccessRequestRecord(TenantRecord):
    platform_id: str
    access_mode: AccessModeName
    scope: dict[str, Any]
    justification: str = ""
    duration: str
    requested_by: str
    principal: str | None = None
    state: AccessRequestState = "submitted"
    reason: str | None = None
    policy_results: list[dict[str, Any]] = Field(default_factory=list)
    plan_preview: dict[str, Any] | None = None
    approvals: list[AccessApproval] = Field(default_factory=list)
    decided_at: datetime | None = None
    grant_id: str | None = None


class AccessGrantRecord(TenantRecord):
    request_id: str
    platform_id: str
    granted_mode: AccessModeName
    granted_scope: dict[str, Any]
    role_name: str
    principal: str | None = None
    statements: list[str] = Field(default_factory=list)
    state: AccessGrantState = "active"
    expires_at: datetime
    next_review_at: datetime | None = None
    review_deadline: datetime | None = None
    last_reviewed_at: datetime | None = None
    revoked_at: datetime | None = None
    revoke_requested_at: datetime | None = None
    resource_id: str | None = None


class PlatformResource(TenantRecord):
    environment_id: str | None = None
    component_type: str
    provider_id: str
    external_id: str
    name: str
    managed: Literal["provisioned", "registered"] = "registered"
    dataobs_ref: str | None = None
    state: Literal["active", "retired"] = "active"
    retired_at: datetime | None = None


class ConnectorPluginRecord(TenantRecord):
    plugin_id: str
    platform_id: str
    version: str
    manifest: dict[str, Any] = Field(default_factory=dict)
    signature_valid: bool


class TriageEntry(TenantRecord):
    """Persistent Night_Shift triage of one incident. ``reserved`` claims the incident, ``done`` holds the result."""

    incident_id: str
    state: Literal["reserved", "done"] = "reserved"
    triaged_at: datetime | None = None
    cause_kinds: list[str] = Field(default_factory=list)
    summary: str = ""
    actions: list[str] = Field(default_factory=list)
    pending_decisions: list[str] = Field(default_factory=list)


class AccessNotice(TenantRecord):
    """A notice for one user about an access request. ``read_at`` is set when the user has seen it."""

    user_id: str
    request_id: str
    kind: str
    message: str = ""
    read_at: datetime | None = None


class WebhookThrottleWindow(TenantRecord):
    """Count of webhook audit events written for one registration in one time window."""

    registration_id: str
    window_start: datetime
    count: int = Field(ge=0)
