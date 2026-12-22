"""SRE operation models (requirements 20.1 to 20.15). Field names follow ``rest-api-v1.yaml``.

Stored records carry ``tenant_id``. The repository stamps it from the ``TenantContext``, never from the caller.
"""

from __future__ import annotations
from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

Risk = Literal["low", "medium", "high"]
AlertSeverity = Literal["low", "medium", "high", "critical"]
RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


class Slo(BaseModel):
    id: str
    resource_id: str
    target: float = Field(gt=0, lt=1)
    window: str
    indicator: str
    burn_threshold: float = Field(default=1.0, gt=0)


class SloStatus(BaseModel):
    """Result of ``compute_slo``. ``no_data`` carries no numbers and never raises an alert."""

    slo_id: str | None = None
    status: Literal["ok", "no_data"]
    attainment: float | None = None
    error_budget_remaining: float | None = None
    burn_rate: float | None = None
    exhausted: bool = False
    alert: bool = False


class Alert(BaseModel):
    """One alert as it arrives from DataObs. ``tenant_id`` is checked against the context, never trusted."""

    tenant_id: str
    rule_id: str
    resource_id: str
    symptom_key: str = ""
    severity: AlertSeverity = "medium"
    title: str = ""
    observed_at: datetime


class ApprovedChangeWindow(BaseModel):
    id: str = Field(min_length=1)
    start: datetime
    end: datetime
    resource_ids: list[str] = Field(default_factory=list)


class AlertZeroMetrics(BaseModel):
    volume: int
    deduplication_ratio: float | None = None
    suppressed_count: int
    actionable_backlog: int
    observability_status: str = "ok"


class OnCallShift(BaseModel):
    user_id: str
    start: datetime
    end: datetime


class OnCallSchedule(BaseModel):
    id: str = ""
    tenant_id: str = ""
    rotation: list[OnCallShift] = Field(default_factory=list)
    escalation: list[str] = Field(default_factory=list)
    business_hours: dict[str, Any] = Field(default_factory=dict)


class OnCallResolution(BaseModel):
    """``primary`` is ``None`` only when no shift covers the time."""

    primary: str | None
    escalation: list[str]


class StandingScope(BaseModel):
    """An empty list covers nothing: there is no wildcard."""

    environment_ids: list[str] = Field(default_factory=list)
    resource_types: list[str] = Field(default_factory=list)
    runbook_ids: list[str] = Field(default_factory=list)


class StandingApprovalRequest(BaseModel):
    scope: StandingScope
    risk_ceiling: Risk = "low"
    expires_at: datetime
    max_uses: int


class StandingApproval(BaseModel):
    id: str = ""
    tenant_id: str = ""
    scope: StandingScope
    risk_ceiling: Risk = "low"
    expires_at: datetime
    max_uses: int
    uses: int = 0
    created_by: str = ""
    created_at: datetime | None = None


class RunbookAction(BaseModel):
    """What Night_Shift wants to do, as seen by the approval check."""

    model_config = ConfigDict(frozen=True)
    environment_id: str
    resource_type: str
    runbook_id: str
    risk: Risk


class Runbook(BaseModel):
    """Declarative runbook. ``kind`` tells the worker how to run it; DPE agents never execute it."""

    id: str
    tenant_id: str = ""
    title: str
    cause_kinds: list[str] = Field(default_factory=list)
    kind: Literal["worker_action", "blueprint_patch"] = "worker_action"
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    preconditions: list[str] = Field(default_factory=list)
    verification: list[str] = Field(default_factory=list)
    risk: Risk = "low"


class RunbookJob(BaseModel):
    model_config = ConfigDict(frozen=True)
    tenant_id: str
    incident_id: str
    runbook_id: str
    kind: Literal["worker_action", "blueprint_patch"]
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    environment_id: str
    resource_id: str
    resource_type: str
    risk: Risk
    standing_approval_id: str


class ResourceInfo(BaseModel):
    environment_id: str
    resource_type: str


class TriageRecord(BaseModel):
    """What Night_Shift did with one incident. ``id`` is the incident id, which makes triage idempotent."""

    id: str
    tenant_id: str = ""
    triaged_at: datetime
    cause_kinds: list[str] = Field(default_factory=list)
    summary: str = ""
    actions: list[str] = Field(default_factory=list)
    pending_decisions: list[str] = Field(default_factory=list)


class HandoverContent(BaseModel):
    incidents_handled: list[str] = Field(default_factory=list)
    actions_taken: list[str] = Field(default_factory=list)
    open_incidents: list[str] = Field(default_factory=list)
    pending_decisions: list[str] = Field(default_factory=list)
    notice: str = ""


class HandoverReport(BaseModel):
    id: str = ""
    tenant_id: str = ""
    period_start: datetime
    period_end: datetime
    content: HandoverContent
