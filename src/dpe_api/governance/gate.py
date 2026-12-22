"""The pure governance gate. Apply is allowed if and only if ``unmet`` is empty."""

from __future__ import annotations
from datetime import datetime
from dpe.tenancy import Role
from dpe_api.governance.models import (
    UNMET_APPROVALS,
    UNMET_FREEZE,
    UNMET_POLICY,
    UNMET_PREDECESSOR,
    UNMET_TICKET,
    UNMET_WINDOW,
    ChangeRequest,
    GateResult,
    GovernanceProfile,
)
from dpe_api.governance.windows import window_contains
from dpe_store.models import ChangeRequestKind


def validate_break_glass(reason: str | None, role: Role) -> bool:
    """Break-glass is accepted only from an admin with a non-blank reason."""
    return role == Role.admin and bool(reason and reason.strip())


def is_valid_break_glass(cr: ChangeRequest) -> bool:
    return (
        cr.kind == ChangeRequestKind.break_glass
        and bool(cr.reason and cr.reason.strip())
        and cr.break_glass_admin_approved
    )


def distinct_approvers(cr: ChangeRequest) -> set[str]:
    approvers = {a.approver_id for a in cr.approvals}
    if cr.separation_of_duties:
        approvers.discard(cr.requested_by)
    return approvers


class GovernanceGate:
    def evaluate(self, cr: ChangeRequest, profile: GovernanceProfile, now: datetime) -> GateResult:
        unmet: list[str] = []
        if is_valid_break_glass(cr):
            # Break-glass skips predecessor, approval count, window, freeze, ticket and overridable policy failures.
            # It still fails on a blocking failure of a non-overridable policy rule (governance.md invariant 7).
            if cr.non_overridable_blocking_rule_ids:
                unmet.append(UNMET_POLICY)
            return GateResult(allowed=not unmet, unmet=unmet)
        predecessor_detail = None
        if (
            profile.require_predecessor_applied
            and cr.predecessor_environment_id is not None
            and cr.blueprint_fingerprint not in {a.fingerprint for a in cr.predecessor_applied}
        ):
            unmet.append(UNMET_PREDECESSOR)
            latest = cr.predecessor_applied[-1] if cr.predecessor_applied else None
            predecessor_detail = {
                "proposed_fingerprint": cr.blueprint_fingerprint,
                "predecessor_fingerprint": latest.fingerprint if latest else None,
                "predecessor_applied_version": latest.version if latest else None,
            }
        if len(distinct_approvers(cr)) < profile.required_approvals:
            unmet.append(UNMET_APPROVALS)
        if profile.allowed_windows and not any(window_contains(w, now) for w in profile.allowed_windows):
            unmet.append(UNMET_WINDOW)
        if profile.freeze_active:
            unmet.append(UNMET_FREEZE)
        if profile.require_ticket and cr.ticket.status != "valid":
            unmet.append(UNMET_TICKET)
        if cr.blocking_policy_rule_ids or cr.non_overridable_blocking_rule_ids:
            unmet.append(UNMET_POLICY)
        return GateResult(allowed=not unmet, unmet=unmet, predecessor=predecessor_detail)
