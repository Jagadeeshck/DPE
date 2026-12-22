"""Properties 26, 27 and 28: gate completeness, break-glass acceptance and the production approval floor."""

from __future__ import annotations
import re
from datetime import datetime, timedelta, timezone
from hypothesis import given, settings
from hypothesis import strategies as st
from dpe.tenancy import Role
from dpe_api.governance import (
    ApprovalFact,
    ChangeRequest,
    ChangeWindow,
    GovernanceGate,
    GovernanceProfile,
    TicketCheck,
    default_profile,
    resolve_profile,
    validate_break_glass,
)
from dpe_api.governance.models import AppliedBlueprint
from dpe_store.models import ChangeRequestKind, EnvironmentType

NOW = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)
USERS = ["u1", "u2", "u3", "u4", "u5"]
FINGERPRINTS = ["fp-a", "fp-b", "fp-c"]  # equal version numbers with different content are different Blueprints
RULES = ["PLAINTEXT_SECRET", "PROD_OBSERVABILITY_REQUIRED", "PLACEHOLDER_NETWORKING"]
reasons = st.one_of(
    st.none(),
    st.sampled_from(["", " ", "\t\n "]),
    st.text(min_size=1, max_size=20, alphabet=st.characters(categories=["L", "N"])),
)


@st.composite
def windows(draw) -> ChangeWindow:
    start = NOW + timedelta(hours=draw(st.integers(-24 * 30, 24 * 30)))
    end = start + timedelta(hours=draw(st.integers(0, 72)))
    return ChangeWindow(start=start, end=end, recurrence=draw(st.sampled_from([None, None, "daily", "weekly"])))


@st.composite
def profiles(draw) -> GovernanceProfile:
    return GovernanceProfile(
        required_approvals=draw(st.integers(0, 4)),
        allowed_windows=draw(st.lists(windows(), max_size=3)),
        freeze_active=draw(st.booleans()),
        require_ticket=draw(st.booleans()),
        require_predecessor_applied=draw(st.booleans()),
    )


@st.composite
def change_requests(draw) -> ChangeRequest:
    blocking = draw(st.lists(st.sampled_from(RULES), unique=True, max_size=3))
    non_overridable = [r for r in blocking if draw(st.booleans())]
    return ChangeRequest(
        kind=draw(st.sampled_from(list(ChangeRequestKind))),
        environment_id="env",
        blueprint_version=draw(st.integers(1, 4)),
        requested_by=draw(st.sampled_from(USERS)),
        predecessor_environment_id=draw(st.sampled_from([None, "pred"])),
        blueprint_fingerprint=draw(st.sampled_from(FINGERPRINTS)),
        predecessor_applied=tuple(
            AppliedBlueprint(version=draw(st.integers(1, 4)), fingerprint=draw(st.sampled_from(FINGERPRINTS)))
            for _ in range(draw(st.integers(0, 4)))
        ),
        approvals=tuple(ApprovalFact(approver_id=u) for u in draw(st.lists(st.sampled_from(USERS), max_size=8))),
        separation_of_duties=draw(st.booleans()),
        ticket=TicketCheck(status=draw(st.sampled_from(["absent", "valid", "invalid", "unverified"]))),
        blocking_policy_rule_ids=tuple(blocking),
        non_overridable_blocking_rule_ids=tuple(non_overridable),
        reason=draw(reasons),
        break_glass_admin_approved=draw(st.booleans()),
    )


def _in_window(window: ChangeWindow, now: datetime) -> bool:
    """Brute force: try every repetition of the window."""
    step = {None: None, "daily": timedelta(days=1), "weekly": timedelta(days=7)}[window.recurrence]
    if step is None:
        return window.start <= now <= window.end
    return any(window.start + k * step <= now <= window.end + k * step for k in range(0, 200))


def _oracle(cr: ChangeRequest, profile: GovernanceProfile, now: datetime) -> list[str]:
    reason_given = cr.reason is not None and re.sub(r"\s", "", cr.reason) != ""
    break_glass = cr.kind == ChangeRequestKind.break_glass and reason_given and cr.break_glass_admin_approved
    expected: list[str] = []
    if not break_glass:
        applied_in_predecessor = cr.blueprint_fingerprint in {a.fingerprint for a in cr.predecessor_applied}
        if profile.require_predecessor_applied and cr.predecessor_environment_id and not applied_in_predecessor:
            expected.append("predecessor")
        people = {a.approver_id for a in cr.approvals} - ({cr.requested_by} if cr.separation_of_duties else set())
        if len(people) < profile.required_approvals:
            expected.append("approvals")
        if profile.allowed_windows and not any(_in_window(w, now) for w in profile.allowed_windows):
            expected.append("window")
        if profile.freeze_active:
            expected.append("freeze")
        if profile.require_ticket and cr.ticket.status != "valid":
            expected.append("ticket")
    blocked = (
        set(cr.non_overridable_blocking_rule_ids)
        if break_glass
        else (set(cr.blocking_policy_rule_ids) | set(cr.non_overridable_blocking_rule_ids))
    )
    if blocked:
        expected.append("policy")
    return expected


# Feature: dpe-multitenant-platform, Property 26: Governance gate completeness
@settings(max_examples=300, deadline=None)
@given(cr=change_requests(), profile=profiles(), hours=st.integers(-24 * 20, 24 * 20))
def test_gate_returns_exactly_the_unmet_conditions(cr, profile, hours) -> None:
    now = NOW + timedelta(hours=hours)
    result = GovernanceGate().evaluate(cr, profile, now)
    assert result.unmet == _oracle(cr, profile, now)
    assert result.allowed == (not result.unmet)
    # the predecessor condition carries both fingerprints and the predecessor's applied version number
    if "predecessor" in result.unmet:
        latest = cr.predecessor_applied[-1] if cr.predecessor_applied else None
        assert result.predecessor == {
            "proposed_fingerprint": cr.blueprint_fingerprint,
            "predecessor_fingerprint": latest.fingerprint if latest else None,
            "predecessor_applied_version": latest.version if latest else None,
        }
    else:
        assert result.predecessor is None


def test_duplicate_approvers_count_once_and_requester_is_excluded_under_separation_of_duties() -> None:
    profile = GovernanceProfile(required_approvals=2)
    base = dict(environment_id="e", blueprint_version=1, requested_by="u1")
    twice = ChangeRequest(**base, approvals=(ApprovalFact(approver_id="u2"), ApprovalFact(approver_id="u2")))
    assert GovernanceGate().evaluate(twice, profile, NOW).unmet == ["approvals"]
    own = ChangeRequest(
        **base, separation_of_duties=True, approvals=(ApprovalFact(approver_id="u1"), ApprovalFact(approver_id="u2"))
    )
    assert GovernanceGate().evaluate(own, profile, NOW).unmet == ["approvals"]
    two = ChangeRequest(**base, approvals=(ApprovalFact(approver_id="u1"), ApprovalFact(approver_id="u2")))
    assert GovernanceGate().evaluate(two, profile, NOW).allowed


def test_valid_break_glass_skips_all_but_non_overridable_policy() -> None:
    profile = GovernanceProfile(
        required_approvals=3,
        freeze_active=True,
        require_ticket=True,
        allowed_windows=[ChangeWindow(start=NOW - timedelta(days=2), end=NOW - timedelta(days=1))],
    )
    base = dict(
        kind=ChangeRequestKind.break_glass,
        environment_id="e",
        blueprint_version=2,
        requested_by="u1",
        predecessor_environment_id="p",
        reason="outage",
        break_glass_admin_approved=True,
    )
    assert (
        GovernanceGate()
        .evaluate(ChangeRequest(**base, blocking_policy_rule_ids=("PLAINTEXT_SECRET",)), profile, NOW)
        .allowed
    )
    blocked = ChangeRequest(
        **base, blocking_policy_rule_ids=("PLAINTEXT_SECRET",), non_overridable_blocking_rule_ids=("PLAINTEXT_SECRET",)
    )
    assert GovernanceGate().evaluate(blocked, profile, NOW).unmet == ["policy"]


# Feature: dpe-multitenant-platform, Property 27: Break-glass requirements
@settings(max_examples=200, deadline=None)
@given(role=st.sampled_from(list(Role)), reason=reasons)
def test_break_glass_accepted_only_for_admin_with_a_reason(role, reason) -> None:
    expected = role == Role.admin and reason is not None and re.sub(r"\s", "", reason) != ""
    assert validate_break_glass(reason, role) is expected


# Feature: dpe-multitenant-platform, Property 28: Production approval floor
@settings(max_examples=200, deadline=None)
@given(
    env_type=st.sampled_from(list(EnvironmentType)),
    env_profile=st.none() | profiles(),
    tenant_default=st.none() | profiles(),
)
def test_profile_resolution_floors_production_at_one_approval(env_type, env_profile, tenant_default) -> None:
    resolved = resolve_profile(env_type, env_profile, tenant_default)
    chosen = env_profile or tenant_default
    if chosen is None:
        assert resolved == default_profile(env_type)
    elif env_type == EnvironmentType.production:
        assert resolved.required_approvals == max(chosen.required_approvals, 1)
    else:
        assert resolved == chosen
    if env_type == EnvironmentType.production:
        assert resolved.required_approvals >= 1
