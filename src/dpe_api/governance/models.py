"""Governance value types (docs/contracts/governance.md). All models are frozen and free of I/O."""

from __future__ import annotations
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from dpe_store.models import ChangeRequestKind

UNMET_PREDECESSOR = "predecessor"
UNMET_APPROVALS = "approvals"
UNMET_WINDOW = "window"
UNMET_FREEZE = "freeze"
UNMET_TICKET = "ticket"
UNMET_POLICY = "policy"
# The order in which unmet conditions are reported.
UNMET_ORDER = (UNMET_PREDECESSOR, UNMET_APPROVALS, UNMET_WINDOW, UNMET_FREEZE, UNMET_TICKET, UNMET_POLICY)
RECURRENCES = frozenset({"daily", "weekly"})


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class ChangeWindow(_Frozen):
    start: datetime
    end: datetime
    recurrence: str | None = None


class GovernanceProfile(_Frozen):
    required_approvals: int = Field(default=0, ge=0)
    allowed_windows: list[ChangeWindow] = Field(default_factory=list)
    freeze_active: bool = False
    require_ticket: bool = False
    ticket_system: Literal["servicenow", "jira"] | None = None
    allow_standing_approvals: bool = False
    drift_schedule: str | None = None
    require_predecessor_applied: bool = True
    allow_external_write: bool = False


class GateResult(_Frozen):
    allowed: bool
    unmet: list[str] = Field(default_factory=list)
    # Present when ``predecessor`` is unmet: the proposed fingerprint, the predecessor's latest applied fingerprint
    # and its Blueprint version number (both None when the predecessor has applied nothing).
    predecessor: dict[str, str | int | None] | None = None


class AppliedBlueprint(_Frozen):
    """A Blueprint a predecessor environment applied successfully: its version number there and its fingerprint."""

    version: int
    fingerprint: str


class ApprovalFact(_Frozen):
    approver_id: str


class TicketCheck(_Frozen):
    """Result of checking the change ticket, computed before the gate runs so that the gate stays pure."""

    status: Literal["absent", "valid", "invalid", "unverified"] = "absent"
    observed_state: str | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None


class ChangeRequest(_Frozen):
    """Snapshot of the facts the gate needs. It is not the stored ``ChangeRequestRecord``."""

    id: str | None = None
    kind: ChangeRequestKind = ChangeRequestKind.standard
    environment_id: str
    blueprint_version: int
    requested_by: str
    predecessor_environment_id: str | None = None
    blueprint_fingerprint: str = ""
    # Succeeded applies of the predecessor environment, oldest first. Version counters are per environment, so the
    # promotion check compares content (the fingerprint), not version numbers.
    predecessor_applied: tuple[AppliedBlueprint, ...] = ()
    approvals: tuple[ApprovalFact, ...] = ()
    separation_of_duties: bool = False
    ticket: TicketCheck = Field(default_factory=TicketCheck)
    blocking_policy_rule_ids: tuple[str, ...] = ()
    non_overridable_blocking_rule_ids: tuple[str, ...] = ()
    reason: str | None = None
    break_glass_admin_approved: bool = False
