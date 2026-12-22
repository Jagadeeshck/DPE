"""The single apply guard. Apply and destroy run only with a matching approved Approval of the same plan."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from dpe_api.governance.gate import GovernanceGate
from dpe_api.governance.models import UNMET_TICKET, ChangeRequest, GovernanceProfile
from dpe_store.models import ApprovalDecision, DeploymentRun, RunAction, RunStatus
APPROVAL_REQUIRED = "approval_required"
PLAN_STALE = "plan_stale"
GOVERNANCE_BLOCKED = "governance_blocked"
TICKET_INVALID = "ticket_invalid"
TICKET_UNVERIFIED = "ticket_unverified"
# gate(plan_run, approval, action) -> True when governance (windows, freeze, ticket, N approvers) allows the change.
Gate = Callable[[DeploymentRun, Any, str], bool]


@dataclass(frozen=True)
class GovernanceInput:
    """Everything the governance gate needs, already hydrated by the caller."""
    cr: ChangeRequest
    profile: GovernanceProfile
    now: datetime


@dataclass(frozen=True)
class ApplyDecision:
    allowed: bool
    code: str | None = None
    unmet: tuple[str, ...] = ()
    detail: dict | None = None


def _governance_decision(governance: GovernanceInput) -> ApplyDecision:
    result = GovernanceGate().evaluate(governance.cr, governance.profile, governance.now)
    if result.allowed:
        return ApplyDecision(True)
    unmet = tuple(result.unmet)
    if unmet == (UNMET_TICKET,):
        ticket = governance.cr.ticket
        code = TICKET_UNVERIFIED if ticket.status == "unverified" else TICKET_INVALID
        return ApplyDecision(False, code, unmet, {"ticket_status": ticket.status,
                                                  "observed_state": ticket.observed_state})
    detail = {"predecessor": result.predecessor} if result.predecessor is not None else None
    return ApplyDecision(False, GOVERNANCE_BLOCKED, unmet, detail)


def check_apply(plan_run: DeploymentRun | None, approval: Any | None, blueprint_version: int, action: str,
                gate: Gate | None = None, governance: GovernanceInput | None = None) -> ApplyDecision:
    if plan_run is None or plan_run.action != RunAction.plan or plan_run.status != RunStatus.succeeded:
        return ApplyDecision(False, APPROVAL_REQUIRED)
    if (approval is None or approval.decision != ApprovalDecision.approved or approval.type.value != action
            or approval.run_id != plan_run.id):
        return ApplyDecision(False, APPROVAL_REQUIRED)
    if plan_run.blueprint_version != blueprint_version:
        return ApplyDecision(False, PLAN_STALE)
    if gate is not None and not gate(plan_run, approval, action):
        return ApplyDecision(False, GOVERNANCE_BLOCKED)
    if governance is not None:
        return _governance_decision(governance)
    return ApplyDecision(True)


def can_apply(plan_run: DeploymentRun | None, approval: Any | None, blueprint_version: int, action: str,
              gate: Gate | None = None, governance: GovernanceInput | None = None) -> bool:
    return check_apply(plan_run, approval, blueprint_version, action, gate, governance).allowed
