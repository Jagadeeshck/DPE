"""Standing approvals for Night_Shift runbooks (requirements 20.9 to 20.11)."""

from __future__ import annotations
from datetime import datetime
from typing import NamedTuple
from dpe.tenancy import Role, TenantContext
from dpe_obs.sre.models import RISK_ORDER, RunbookAction, StandingApproval, StandingApprovalRequest
from dpe_obs.sre.protocols import AuditSink, ProfileLookup


class StandingApprovalProhibited(PermissionError):
    """The environment's Governance_Profile does not allow standing approvals."""

    code = "standing_approval_prohibited"


class Authorization(NamedTuple):
    executed: bool
    approval_id: str | None
    reason: str


def create_standing_approval(
    ctx: TenantContext, request: StandingApprovalRequest, profiles: ProfileLookup, repo, audit: AuditSink, now: datetime
) -> StandingApproval:
    """``repo`` is ``SreRepositoryView.standing_approvals``. Raises ``PermissionError`` for a suspended tenant or a
    role other than approver or admin, ``StandingApprovalProhibited`` when a profile forbids it, ``ValueError`` for
    an invalid request.
    """
    if ctx.is_suspended:
        raise PermissionError("suspended tenants are read-only")
    if ctx.role not in (Role.approver, Role.admin):
        raise PermissionError("only approvers and admins can create standing approvals")
    scope = request.scope
    for environment_id in scope.environment_ids:
        if not profiles.allows_standing_approvals(ctx, environment_id):
            raise StandingApprovalProhibited(f"environment {environment_id} does not allow standing approvals")
    if request.risk_ceiling != "low":
        raise ValueError("risk_ceiling must be low")
    if request.expires_at <= now:
        raise ValueError("expires_at must be in the future")
    if request.max_uses < 1:
        raise ValueError("max_uses must be at least 1")
    if not (scope.environment_ids and scope.resource_types and scope.runbook_ids):
        raise ValueError("scope lists must not be empty")
    approval = repo.create(
        StandingApproval(
            scope=scope,
            risk_ceiling=request.risk_ceiling,
            expires_at=request.expires_at,
            max_uses=request.max_uses,
            created_by=ctx.user_id,
            created_at=now,
        )
    )
    audit.append(
        "standing_approval.created",
        "standing_approval",
        approval.id,
        {
            "environment_ids": list(scope.environment_ids),
            "resource_types": list(scope.resource_types),
            "runbook_ids": list(scope.runbook_ids),
            "risk_ceiling": approval.risk_ceiling,
            "expires_at": approval.expires_at.isoformat(),
            "max_uses": approval.max_uses,
        },
    )
    return approval


def authorize_runbook_action(
    action: RunbookAction, approvals: list[StandingApproval], allows_standing: bool, now: datetime
) -> Authorization:
    """Executed iff the profile allows standing approvals and some approval covers the action's environment,
    resource type and runbook, is unexpired, has uses left and has a risk ceiling at or above the action's risk.
    """
    if not allows_standing:
        return Authorization(False, None, "profile_prohibits_standing_approvals")
    covering = [
        a
        for a in approvals
        if action.environment_id in a.scope.environment_ids
        and action.resource_type in a.scope.resource_types
        and action.runbook_id in a.scope.runbook_ids
        and a.expires_at > now
        and a.uses < a.max_uses
        and RISK_ORDER[a.risk_ceiling] >= RISK_ORDER[action.risk]
    ]
    if not covering:
        return Authorization(False, None, "no_covering_standing_approval")
    chosen = min(covering, key=lambda a: (a.expires_at, a.id))
    return Authorization(True, chosen.id, "covered_by_standing_approval")
