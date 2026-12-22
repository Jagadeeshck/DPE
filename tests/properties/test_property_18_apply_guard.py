"""Apply guard (task 6.4)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS, build_app, open_repo
from dpe.tenancy import Role
from dpe_api.dependencies import get_runner
from dpe_api.governance import can_apply, check_apply
from dpe_api.governance.apply_guard import APPROVAL_REQUIRED, GOVERNANCE_BLOCKED, PLAN_STALE
from dpe_store.models import (
    Approval,
    ApprovalDecision,
    ApprovalType,
    ConnectionStatus,
    DeploymentRun,
    EnvironmentType,
    RunAction,
    RunStatus,
    SecretRef,
)

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ACTIONS = ["apply", "destroy"]
versions = st.integers(min_value=1, max_value=4)


def _plan(plan_id: str, status: RunStatus, action: RunAction, version: int) -> DeploymentRun:
    return DeploymentRun(id=plan_id, tenant_id="t", created_at=NOW, updated_at=NOW, project_id="p",
                         environment_id="e", blueprint_id="b", blueprint_version=version, action=action,
                         status=status, requested_by="u")


def _approval(decision: ApprovalDecision, kind: ApprovalType, run_id: str) -> Approval:
    return Approval(id="a1", tenant_id="t", created_at=NOW, run_id=run_id, type=kind, decision=decision)


FAULTS = ["no_plan", "plan_not_succeeded", "not_a_plan", "stale", "no_approval", "not_approved", "wrong_type",
          "wrong_run"]


@st.composite
def guard_cases(draw):
    """Start from a case the guard accepts and break zero, one or two conditions, so each fault is common."""
    faults = draw(st.one_of(st.just(frozenset()), st.frozensets(st.sampled_from(FAULTS), min_size=1, max_size=2)))
    action = draw(st.sampled_from(ACTIONS))
    version = draw(versions)
    plan = None
    if "no_plan" not in faults:
        status = draw(st.sampled_from([s for s in RunStatus if s != RunStatus.succeeded])) \
            if "plan_not_succeeded" in faults else RunStatus.succeeded
        kind = draw(st.sampled_from([a for a in RunAction if a != RunAction.plan])) \
            if "not_a_plan" in faults else RunAction.plan
        plan = _plan("r1", status, kind, version + draw(st.integers(1, 3)) if "stale" in faults else version)
    approval = None
    if "no_approval" not in faults:
        decision = draw(st.sampled_from([d for d in ApprovalDecision if d != ApprovalDecision.approved])) \
            if "not_approved" in faults else ApprovalDecision.approved
        kind = ApprovalType.destroy if (action == "apply") == ("wrong_type" in faults) else ApprovalType.apply
        approval = _approval(decision, kind, draw(st.sampled_from(["r2", "r3"])) if "wrong_run" in faults else "r1")
    return plan, approval, version, action


def oracle_allows(plan, approval, version: int, action: str) -> bool:
    """Written from the property text, not from the implementation."""
    return (plan is not None
            and plan.action.value == "plan" and plan.status.value == "succeeded"
            and approval is not None
            and approval.decision.value == "approved"
            and approval.type.value == action
            and approval.run_id == plan.id
            and plan.blueprint_version == version)


# Feature: dpe-multitenant-platform, Property 18: Apply guard
@PROPERTY_SETTINGS
@given(case=guard_cases())
def test_can_apply_is_true_if_and_only_if_every_condition_holds(case):
    plan, approval, version, action = case
    allowed = oracle_allows(plan, approval, version, action)
    assert can_apply(plan, approval, version, action) is allowed
    decision = check_apply(plan, approval, version, action)
    assert decision.allowed is allowed
    if allowed:
        assert decision.code is None
    else:
        assert decision.code in (APPROVAL_REQUIRED, PLAN_STALE)
        # A stale plan is reported only when the approval itself is good.
        if decision.code == PLAN_STALE:
            assert plan.blueprint_version != version and plan.status == RunStatus.succeeded
            assert approval.decision == ApprovalDecision.approved and approval.run_id == plan.id


# Feature: dpe-multitenant-platform, Property 18: Apply guard
@PROPERTY_SETTINGS
@given(case=guard_cases(), gate_result=st.booleans())
def test_governance_can_only_restrict_never_widen(case, gate_result):
    plan, approval, version, action = case
    gated = check_apply(plan, approval, version, action, gate=lambda *_: gate_result)
    base = oracle_allows(plan, approval, version, action)
    assert gated.allowed is (base and gate_result)
    if base and not gate_result:
        assert gated.code == GOVERNANCE_BLOCKED
    assert can_apply(plan, approval, version, action, gate=lambda *_: gate_result) is gated.allowed


# Feature: dpe-multitenant-platform, Property 18: Apply guard
@PROPERTY_SETTINGS
@given(version=versions, action=st.sampled_from(ACTIONS))
def test_an_approval_of_the_other_type_never_authorises(version, action):
    other = "destroy" if action == "apply" else "apply"
    plan = _plan("r1", RunStatus.succeeded, RunAction.plan, version)
    good = _approval(ApprovalDecision.approved, ApprovalType(action), "r1")
    wrong = _approval(ApprovalDecision.approved, ApprovalType(other), "r1")
    assert can_apply(plan, good, version, action)
    assert not can_apply(plan, wrong, version, action)
    assert check_apply(plan, wrong, version, action).code == APPROVAL_REQUIRED


# HTTP ------------------------------------------------------------------------------------------------------

class FakeRunner:
    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        return {"outputs": {}}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    patch = pytest.MonkeyPatch()
    patch.setenv("DPE_WORK_ROOT", str(tmp_path_factory.mktemp("work")))
    with open_repo("memory") as repo:
        harness = build_app(repo)
        harness.app.dependency_overrides[get_runner] = lambda: FakeRunner()
        yield harness, harness.add_tenant()
    patch.undo()


def _setup(harness, tenant: str):
    """Tenant repository, an environment with an active account, and one blueprint version."""
    tenant_repo = harness.repo.for_tenant(harness.ctx(tenant))
    project = tenant_repo.projects.create("unit-test-project")
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/unit-test", scope=tenant)
    conn = tenant_repo.connections.create("aws", "unit-test-conn", ref)
    tenant_repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = tenant_repo.accounts.create("aws", "000000000000", conn.id)
    tenant_repo.accounts.set_status(account.id, ConnectionStatus.active)
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development,
                                          account_id=account.id)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [{"type": "kafka", "mode": "managed"}])
    return tenant_repo, blueprint


def _plan_run(tenant_repo, blueprint, final: RunStatus | None):
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    if final is not None:
        tenant_repo.runs.transition(run.id, RunStatus.running)
        tenant_repo.runs.transition(run.id, final)
    return run


approval_lists = st.lists(st.tuples(st.sampled_from(list(ApprovalType)), st.sampled_from(list(ApprovalDecision)),
                                    st.booleans()), max_size=3)


# Feature: dpe-multitenant-platform, Property 18: Apply guard
@PROPERTY_SETTINGS
@given(final=st.sampled_from([None, RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled]),
       approvals=approval_lists, version_shift=st.sampled_from([0, 0, 1, -1]), action=st.sampled_from(ACTIONS))
def test_apply_and_destroy_routes_follow_the_guard(world, final, approvals, version_shift, action):
    harness, tenant = world
    tenant_repo, blueprint = _setup(harness, tenant)
    plan = _plan_run(tenant_repo, blueprint, final)
    other = _plan_run(tenant_repo, blueprint, RunStatus.succeeded)
    for kind, decision, on_other in approvals:
        target = other if on_other else plan
        created = tenant_repo.approvals.create(target.id, kind)
        if decision != ApprovalDecision.pending:
            tenant_repo.approvals.decide(created.id, decision)
    version = blueprint.version + version_shift
    expected = (final == RunStatus.succeeded and version_shift == 0
                and any(k.value == action and d == ApprovalDecision.approved and not on_other
                        for k, d, on_other in approvals))
    resp = harness.client.post(f"/v1/deployments/{action}", headers=harness.headers(tenant, Role.admin),
                               json={"plan_run_id": plan.id, "blueprint_version": version})
    if expected:
        assert resp.status_code == 202, resp.text
        assert resp.json()["action"] == action and resp.json()["plan_run_id"] == plan.id
    else:
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] in (APPROVAL_REQUIRED, PLAN_STALE)
        assert [r.action for r in tenant_repo.runs.list() if r.plan_run_id == plan.id] == []


# Feature: dpe-multitenant-platform, Property 18: Apply guard
@PROPERTY_SETTINGS
@given(approved=st.sampled_from(ACTIONS))
def test_a_destroy_approval_cannot_authorise_apply_and_the_reverse(world, approved):
    harness, tenant = world
    tenant_repo, blueprint = _setup(harness, tenant)
    plan = _plan_run(tenant_repo, blueprint, RunStatus.succeeded)
    created = tenant_repo.approvals.create(plan.id, ApprovalType(approved))
    tenant_repo.approvals.decide(created.id, ApprovalDecision.approved)
    headers = harness.headers(tenant, Role.admin)
    body = {"plan_run_id": plan.id, "blueprint_version": blueprint.version}
    other = "destroy" if approved == "apply" else "apply"
    denied = harness.client.post(f"/v1/deployments/{other}", headers=headers, json=body)
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == APPROVAL_REQUIRED
    allowed = harness.client.post(f"/v1/deployments/{approved}", headers=headers, json=body)
    assert allowed.status_code == 202, allowed.text
