"""Records added in repository contract 1.5.0: remediations, notification channels, DataObs registrations,
connector integrations, access requests and grants, platform resources and connector plugins.
Secrets appear only as ``SecretRef``. Every record except ``AccessApproval`` (stored inside its request) carries one
``tenant_id``.
"""
from __future__ import annotations
from datetime import datetime
from typing import Any, Literal, get_args
from pydantic import BaseModel, ConfigDict, Field
from dpe_store.models import SecretRef, TenantRecord, _Record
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


# Authentication realms (contract 1.9.0) ----------------------------------------------------------------------
RealmType = Literal["native", "oidc", "jwt"]
RealmRole = Literal["viewer", "builder", "approver", "admin"]
LocalUserStatus = Literal["active", "disabled", "pending_delivery"]
AuthSessionStatus = Literal["active", "revoked"]
SigningKeyStatus = Literal["active", "retiring", "retired"]
REALM_TYPES = frozenset(get_args(RealmType))
REALM_ROLES = frozenset(get_args(RealmRole))
NATIVE_LOGIN_MODES = ("enabled", "break_glass_only", "disabled")
# Config keys that must never hold a raw value. A secret goes in as a SecretRef (``{backend, name, scope}``).
RAW_SECRET_KEYS = frozenset({"client_secret", "password", "secret", "token", "private_key", "api_key"})
PLATFORM_SECRET_SCOPE = "platform"


def validate_native_login(value: Any) -> str:
    """Return the tenant setting ``native_login`` (enabled, break_glass_only or disabled). Raises ValueError."""
    if value not in NATIVE_LOGIN_MODES:
        raise ValueError("native_login must be enabled, break_glass_only or disabled")
    return str(value)


MFA_POLICY_ROLES = ("viewer", "builder", "approver", "admin")


def validate_mfa_policy(value: Any) -> dict[str, list[str]]:
    """Return the tenant setting ``mfa_policy`` as ``{"required_roles": [...]}``. Raises ValueError."""
    roles = value.get("required_roles") if isinstance(value, dict) and set(value) <= {"required_roles"} else None
    if not isinstance(roles, list) or any(r not in MFA_POLICY_ROLES for r in roles):
        raise ValueError("mfa_policy must be {required_roles: [...]} with roles viewer, builder, approver or admin")
    return {"required_roles": sorted(set(roles))}


def mfa_policy_roles(settings: dict[str, Any] | None) -> frozenset[str]:
    """Role names a tenant requires MFA for. A missing or malformed policy requires nothing."""
    policy = (settings or {}).get("mfa_policy")
    roles = policy.get("required_roles") if isinstance(policy, dict) else None
    legacy = (settings or {}).get("mfa_required_roles")  # the task 22.11 setting, still honoured
    listed = (roles if isinstance(roles, list) else []) + (legacy if isinstance(legacy, list) else [])
    return frozenset(str(r) for r in listed if isinstance(r, str))


def native_login_mode(settings: dict[str, Any] | None) -> str:
    """The tenant's native login policy. Missing means ``enabled``; an invalid stored value fails closed."""
    value = (settings or {}).get("native_login", "enabled")
    return value if value in NATIVE_LOGIN_MODES else "disabled"


class AuthRealm(TenantRecord):
    """One realm of an ordered authentication chain. ``tenant_id`` is None for a platform realm (operators).
    ``config`` holds non-secret settings and ``SecretRef`` dicts only."""

    tenant_id: str | None = None
    type: RealmType
    name: str = Field(min_length=1, max_length=128)
    order: int = Field(default=0, ge=0)
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime | None = None


class RoleMapping(TenantRecord):
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    roles: list[RealmRole] = Field(min_length=1)
    rules: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime | None = None


class LocalUserMfa(BaseModel):
    """TOTP state. The TOTP secret is a ``SecretRef``; recovery codes are stored only as hashes."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    totp_ref: SecretRef | None = None
    totp_enrolled: bool = False
    recovery_hashes: list[str] = Field(default_factory=list)


class LocalUser(TenantRecord):
    username: str = Field(min_length=1, max_length=128)
    email: str = ""
    password_hash: str
    mfa: LocalUserMfa = Field(default_factory=LocalUserMfa)
    status: LocalUserStatus = "active"
    failed_attempts: int = Field(default=0, ge=0)
    locked_until: datetime | None = None
    must_change_password: bool = False
    password_expires_at: datetime | None = None  # set with must_change_password: the one-time password's end
    last_login_at: datetime | None = None
    updated_at: datetime | None = None


class AuthSession(TenantRecord):
    """A refresh-token family. Only token hashes are stored. ``previous_hashes`` detects reuse after rotation."""

    family_id: str
    user_id: str
    realm_id: str
    current_token_hash: str
    previous_hashes: list[str] = Field(default_factory=list)
    mfa_verified: bool = False  # the second factor was passed in this session (login step or step-up)
    signing_kid: str | None = None  # kid of the key that signed the latest access token of this family
    status: AuthSessionStatus = "active"
    expires_at: datetime
    revoked_reason: str | None = None
    updated_at: datetime | None = None


class SigningKey(_Record):
    """Platform-level key used to sign DPE-issued tokens. The key material sits behind ``secret_ref``."""

    kid: str = Field(min_length=1, max_length=128)
    secret_ref: SecretRef
    status: SigningKeyStatus = "active"
    not_before: datetime
    retire_after: datetime | None = None


# SRE records (contract 1.11.0) -------------------------------------------------------------------------------

SreConfigKind = Literal["slo", "alert_rule", "anomaly_job"]
SreRecordKind = Literal["oncall_schedule", "runbook", "handover_report", "alert_group"]
SreSyncState = Literal["pending", "synced", "sync_failed"]
SRE_CONFIG_KINDS = frozenset(get_args(SreConfigKind))
SRE_RECORD_KINDS = frozenset(get_args(SreRecordKind))
SRE_BOOKKEEPING_KINDS = frozenset({"handover_report", "alert_group"})  # writable while the tenant is suspended


class SreConfigRecord(TenantRecord):
    """DPE's desired state of one SLO, alert rule or anomaly job and the result of the last Kibana sync.
    ``pending_delete`` means the item was removed from the desired list and Kibana still has to delete it."""

    kind: SreConfigKind
    item_id: str
    body: dict[str, Any] = Field(default_factory=dict)
    sync_state: SreSyncState = "pending"
    sync_error: str | None = None
    sync_attempts: int = 0
    pending_delete: bool = False
    updated_at: datetime
    synced_at: datetime | None = None


class SreRecord(TenantRecord):
    """A schedule, runbook, handover report or alert group, stored as one JSON document per ``(kind, item_id)``."""

    kind: SreRecordKind
    item_id: str
    body: dict[str, Any] = Field(default_factory=dict)


class StandingApprovalRecord(TenantRecord):
    scope: dict[str, Any] = Field(default_factory=dict)
    risk_ceiling: Literal["low", "medium", "high"] = "low"
    expires_at: datetime
    max_uses: int = Field(ge=1)
    uses: int = Field(default=0, ge=0)
    created_by: str = ""


class SreState(BaseModel):
    """Per-tenant Night_Shift shift start and the Alert_Zero counters."""

    model_config = ConfigDict(frozen=True)

    shift_start: datetime | None = None
    alert_volume: int = 0
    alert_suppressed: int = 0
