from __future__ import annotations
from datetime import datetime, timezone
import pytest
from dpe_api.governance import (
    ApplyDecision,
    ApprovalFact,
    ChangeRequest,
    GovernanceInput,
    GovernanceProfile,
    TicketCheck,
    can_apply,
    check_apply,
)
from dpe_store.models import Approval, ApprovalDecision, ApprovalType, DeploymentRun, RunAction, RunStatus

NOW = datetime.now(timezone.utc)


def _plan(**kw) -> DeploymentRun:
    base = dict(id="r1", tenant_id="t", created_at=NOW, updated_at=NOW, project_id="p", environment_id="e",
                blueprint_id="b", blueprint_version=1, action=RunAction.plan, status=RunStatus.succeeded,
                requested_by="u")
    return DeploymentRun(**{**base, **kw})


def _approval(**kw) -> Approval:
    base = dict(id="a1", tenant_id="t", created_at=NOW, run_id="r1", type=ApprovalType.apply,
                decision=ApprovalDecision.approved)
    return Approval(**{**base, **kw})


def test_allowed_with_matching_approval() -> None:
    assert check_apply(_plan(), _approval(), 1, "apply") == ApplyDecision(True)
    assert can_apply(_plan(), _approval(type=ApprovalType.destroy), 1, "destroy")


@pytest.mark.parametrize("approval", [
    None,
    _approval(decision=ApprovalDecision.pending),
    _approval(decision=ApprovalDecision.rejected),
    _approval(type=ApprovalType.destroy),
    _approval(run_id="other"),
])
def test_missing_or_mismatched_approval(approval) -> None:
    decision = check_apply(_plan(), approval, 1, "apply")
    assert decision == ApplyDecision(False, "approval_required") and not can_apply(_plan(), approval, 1, "apply")


def test_plan_must_be_a_succeeded_plan() -> None:
    assert check_apply(_plan(status=RunStatus.failed), _approval(), 1, "apply").code == "approval_required"
    assert check_apply(_plan(action=RunAction.apply), _approval(), 1, "apply").code == "approval_required"
    assert check_apply(None, _approval(), 1, "apply").code == "approval_required"


def test_stale_version() -> None:
    assert check_apply(_plan(), _approval(), 2, "apply") == ApplyDecision(False, "plan_stale")


def test_gate_can_block() -> None:
    assert check_apply(_plan(), _approval(), 1, "apply", gate=lambda *_: False) == ApplyDecision(
        False, "governance_blocked")
    assert can_apply(_plan(), _approval(), 1, "apply", gate=lambda *_: True)


def _governance(profile: GovernanceProfile, **cr) -> GovernanceInput:
    base = dict(environment_id="e", blueprint_version=1, requested_by="u")
    return GovernanceInput(ChangeRequest(**{**base, **cr}), profile, NOW)


def test_governance_gate_blocks_with_unmet_conditions() -> None:
    gov = _governance(GovernanceProfile(required_approvals=2, freeze_active=True),
                      approvals=(ApprovalFact(approver_id="a1"),))
    decision = check_apply(_plan(), _approval(), 1, "apply", governance=gov)
    assert decision == ApplyDecision(False, "governance_blocked", ("approvals", "freeze"))
    assert not can_apply(_plan(), _approval(), 1, "apply", governance=gov)


def test_governance_gate_allows_when_everything_is_met() -> None:
    gov = _governance(GovernanceProfile(required_approvals=2),
                      approvals=(ApprovalFact(approver_id="a1"), ApprovalFact(approver_id="a2")))
    assert check_apply(_plan(), _approval(), 1, "apply", governance=gov) == ApplyDecision(True)


def test_governance_runs_after_the_approval_and_stale_checks() -> None:
    gov = _governance(GovernanceProfile(freeze_active=True))
    assert check_apply(_plan(), None, 1, "apply", governance=gov).code == "approval_required"
    assert check_apply(_plan(), _approval(), 2, "apply", governance=gov).code == "plan_stale"


def test_ticket_only_failures_use_ticket_codes() -> None:
    profile = GovernanceProfile(require_ticket=True)
    for status, code in (("absent", "ticket_invalid"), ("invalid", "ticket_invalid"),
                         ("unverified", "ticket_unverified")):
        gov = _governance(profile, ticket=TicketCheck(status=status))
        decision = check_apply(_plan(), _approval(), 1, "apply", governance=gov)
        assert (decision.allowed, decision.code, decision.unmet) == (False, code, ("ticket",))
    both = _governance(GovernanceProfile(require_ticket=True, freeze_active=True))
    assert check_apply(_plan(), _approval(), 1, "apply", governance=both).code == "governance_blocked"


def test_legacy_gate_still_runs_before_governance() -> None:
    gov = _governance(GovernanceProfile())
    assert check_apply(_plan(), _approval(), 1, "apply", gate=lambda *_: False, governance=gov) == ApplyDecision(
        False, "governance_blocked")
