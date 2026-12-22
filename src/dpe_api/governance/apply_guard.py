"""The single apply guard. Apply and destroy run only with a matching approved Approval of the same plan."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable

from dpe_store.models import ApprovalDecision, DeploymentRun, RunAction, RunStatus

APPROVAL_REQUIRED = "approval_required"
PLAN_STALE = "plan_stale"
GOVERNANCE_BLOCKED = "governance_blocked"

# gate(plan_run, approval, action) -> True when governance (windows, freeze, ticket, N approvers) allows the change.
Gate = Callable[[DeploymentRun, Any, str], bool]


@dataclass(frozen=True)
class ApplyDecision:
    allowed: bool
    code: str | None = None


def check_apply(plan_run: DeploymentRun | None, approval: Any | None, blueprint_version: int, action: str,
                gate: Gate | None = None) -> ApplyDecision:
    if plan_run is None or plan_run.action != RunAction.plan or plan_run.status != RunStatus.succeeded:
        return ApplyDecision(False, APPROVAL_REQUIRED)
    if (approval is None or approval.decision != ApprovalDecision.approved or approval.type.value != action
            or approval.run_id != plan_run.id):
        return ApplyDecision(False, APPROVAL_REQUIRED)
    if plan_run.blueprint_version != blueprint_version:
        return ApplyDecision(False, PLAN_STALE)
    if gate is not None and not gate(plan_run, approval, action):
        return ApplyDecision(False, GOVERNANCE_BLOCKED)
    return ApplyDecision(True)


def can_apply(plan_run: DeploymentRun | None, approval: Any | None, blueprint_version: int, action: str,
              gate: Gate | None = None) -> bool:
    return check_apply(plan_run, approval, blueprint_version, action, gate).allowed
