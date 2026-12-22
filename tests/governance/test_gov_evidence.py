"""Evidence bundles (Property 29) and finalisation of change requests, including the ServiceNow outcome update."""

from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from gov_fakes import FakeServiceNow, RecordingNotifier
from gov_helpers import apply, approve, audit_actions, create_cr, ctx_for, plan_env, put_profile, setup_project
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_api.dependencies import get_runner
from dpe_api.governance import evidence
from dpe_api.governance.deps import GovernanceServices
from dpe_api.governance.service import GovernanceService
from dpe_api.tenant_state import TenantState
from dpe_store import InMemoryRepository
from dpe_store.models import (
    ApprovalDecision,
    ApprovalType,
    ChangeRequestState,
    EnvironmentType,
    RunAction,
    RunStatus,
)

NOW = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)
OUTCOMES = {
    RunStatus.succeeded: ChangeRequestState.applied,
    RunStatus.failed: ChangeRequestState.failed,
    RunStatus.cancelled: ChangeRequestState.cancelled,
}


def _terminal_change_request(
    final: RunStatus,
    approvals: int,
    results: list,
    cost,
    log_lines: list[str],
    env_type: EnvironmentType = EnvironmentType.production,
    redactor: Redactor | None = None,
):
    """A change request whose apply run reached ``final``, with a service bound to its tenant."""
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t")
    ctx = TenantContext(tenant.id, "admin-user", Role.admin)
    tenant_repo = repo.for_tenant(ctx)
    project = tenant_repo.projects.create("p")
    env = tenant_repo.environments.create(project.id, "e", env_type)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [], {})
    plan = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    apply_run = tenant_repo.runs.create(blueprint.id, RunAction.apply, plan_run_id=plan.id)
    state = TenantState()
    state.set_evaluation(tenant.id, plan.id, results)
    for line in log_lines:
        state.append_log(tenant.id, apply_run.id, line)
    for _ in range(approvals):
        approval = tenant_repo.approvals.create(plan.id, ApprovalType.apply)
        tenant_repo.approvals.decide(approval.id, ApprovalDecision.approved, "ok")
    record = tenant_repo.change_requests.create(
        env.id,
        plan.id,
        blueprint.version,
        {"plan_summary": {"run_id": plan.id}, "policy_results": results, "cost_estimate": cost},
    )
    tenant_repo.change_requests.update(record.id, apply_run_id=apply_run.id)
    if final == RunStatus.cancelled:
        tenant_repo.runs.transition(apply_run.id, RunStatus.cancelled)
    else:
        tenant_repo.runs.transition(apply_run.id, RunStatus.running)
        tenant_repo.runs.transition(apply_run.id, final)
    service = GovernanceService(
        repo, tenant_repo, ctx, state, GovernanceServices(clock=lambda: NOW), redactor or Redactor()
    )
    return tenant_repo, service, record


words = st.text(min_size=1, max_size=12, alphabet=st.characters(categories=["L", "N"]))
rule_results = st.lists(
    st.fixed_dictionaries(
        {
            "rule_id": words,
            "severity": st.sampled_from(["blocking", "warning"]),
            "passed": st.booleans(),
            "message": words,
        }
    ),
    max_size=4,
)
costs = (
    st.none()
    | st.floats(min_value=0, max_value=1e6, allow_nan=False)
    | st.fixed_dictionaries({"monthly": st.integers(min_value=0, max_value=10**6), "currency": st.just("USD")})
)


# Feature: dpe-multitenant-platform, Property 29: Evidence bundle integrity
@settings(max_examples=150, deadline=None)
@given(
    final=st.sampled_from(sorted(OUTCOMES, key=lambda s: s.value)),
    approvals=st.integers(0, 3),
    results=rule_results,
    cost=costs,
    log_lines=st.lists(words, max_size=5),
    env_type=st.sampled_from(list(EnvironmentType)),
)
def test_every_terminal_change_request_has_a_bundle_whose_checksum_survives_export(
    final, approvals, results, cost, log_lines, env_type
) -> None:
    tenant_repo, service, record = _terminal_change_request(final, approvals, results, cost, log_lines, env_type)
    closed = service.finalize(record.id)
    assert closed.state == OUTCOMES[final]
    stored = tenant_repo.evidence.get_for(record.id)
    assert stored is not None and closed.evidence_checksum == stored.checksum
    content = stored.content
    assert content["plan"]["run_id"] and content["policy_results"] == results and content["cost_estimate"] == cost
    assert len(content["approvals"]) == approvals and len(content["logs"]) == len(log_lines)
    assert [line["message"] for line in content["logs"]] == log_lines and content["notice"]
    # export, serialise, re-parse: the recomputed checksum equals the stored one
    bundle = evidence.EvidenceBundle(stored.content, stored.checksum, content["notice"])
    reparsed = json.loads(json.dumps(evidence.export(bundle)))
    assert evidence.checksum(reparsed["content"]) == stored.checksum == reparsed["checksum"]
    assert evidence.verify(bundle)
    # changing any field changes the checksum
    for key in content:
        tampered = {**content, key: "tampered" if content[key] != "tampered" else "other"}
        assert evidence.checksum(tampered) != stored.checksum
    assert evidence.checksum({**content, "extra": 1}) != stored.checksum
    # finalize is idempotent
    assert service.finalize(record.id) == closed and tenant_repo.evidence.get_for(record.id) == stored


def test_logs_and_approval_comments_are_redacted_before_storage() -> None:
    secret = "hunter2-evidence-test-value"
    redactor = Redactor()
    redactor.add_known(secret)
    tenant_repo, service, record = _terminal_change_request(
        RunStatus.succeeded, 0, [], None, [f"password is {secret}", "plain line"], redactor=redactor
    )
    service.finalize(record.id)
    stored = tenant_repo.evidence.get_for(record.id)
    assert secret not in json.dumps(stored.content) and "plain line" in json.dumps(stored.content)
    assert all(secret not in str(event.metadata) for event in tenant_repo.audit.list())


def test_finalize_leaves_an_open_change_request_alone() -> None:
    tenant_repo, service, record = _terminal_change_request(RunStatus.succeeded, 0, [], None, [])
    tenant_repo.change_requests.update(record.id, apply_run_id=None)
    assert service.finalize(record.id).state == ChangeRequestState.open
    assert tenant_repo.evidence.get_for(record.id) is None
    assert service.finalize("00000000-0000-4000-8000-0000000000ff") is None


# API ------------------------------------------------------------------------------------------------------
class SwitchRunner:
    def __init__(self) -> None:
        self.fail_apply = False

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        if self.fail_apply and not plan_only:
            raise RuntimeError("apply failed")
        return {"outputs": {}}


@pytest.fixture
def switch(world, tmp_path, monkeypatch) -> SwitchRunner:
    monkeypatch.setenv("DPE_WORK_ROOT", str(tmp_path))
    runner = SwitchRunner()
    world.client.app.dependency_overrides[get_runner] = lambda: runner
    return runner


def _production(world, fake: FakeServiceNow, env_type=EnvironmentType.production):
    world.services.ticket_client_factory = fake.factory()
    ids = setup_project(world, envs=(("env", env_type),))
    env = ids["envs"]["env"]
    if env_type == EnvironmentType.production:
        assert (
            put_profile(world, env, required_approvals=1, require_ticket=True, ticket_system="servicenow").status_code
            == 200
        )
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run, ticket_ref="CHG1")
    assert cr.status_code == 201, cr.text
    cr = cr.json()
    fake.set_ticket("CHG1", "approved", NOW - timedelta(hours=1), NOW + timedelta(hours=1), cr["id"])
    return env, run, cr


def _get(world, cr_id: str, suffix: str = "", tenant: str = "a", role: str = "admin"):
    return world.client.get(f"/v1/change-requests/{cr_id}{suffix}", headers=world.headers(tenant, role))


def test_production_outcome_is_posted_to_the_ticket_once(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake)
    assert _get(world, cr["id"], "/evidence").status_code == 404 and fake.updates == []
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    first = _get(world, cr["id"])
    assert first.status_code == 200 and first.json()["state"] == "applied" and first.json()["unmet_conditions"] == []
    assert _get(world, cr["id"]).json() == first.json()
    assert len(fake.updates) == 1
    number, outcome = fake.updates[0]
    assert number == "CHG1" and outcome.status == "applied"
    assert outcome.evidence_link == f"/v1/change-requests/{cr['id']}/evidence"
    assert first.json()["evidence_checksum"] in outcome.summary
    exported = _get(world, cr["id"], "/evidence", role="viewer")
    assert exported.status_code == 200
    body = exported.json()
    assert body["checksum"] == first.json()["evidence_checksum"] == evidence.checksum(body["content"])
    assert set(body["content"]) >= {"plan", "policy_results", "approvals", "cost_estimate", "logs", "ticket", "notice"}
    assert body["content"]["ticket"] == {"ref": "CHG1", "system": "servicenow"} and "KJC InfoTech" in body["notice"]
    assert len(fake.updates) == 1


def test_failed_apply_posts_a_failed_outcome(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake)
    switch.fail_apply = True
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    assert _get(world, cr["id"]).json()["state"] == "failed"
    assert [(n, o.status) for n, o in fake.updates] == [("CHG1", "failed")]


def test_non_production_change_closes_without_a_ticket_update(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake, EnvironmentType.development)
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    body = _get(world, cr["id"]).json()
    assert body["state"] == "applied" and body["evidence_ref"] and fake.updates == []
    assert _get(world, cr["id"], "/evidence").status_code == 200


def _service(world) -> GovernanceService:
    ctx = ctx_for(world)
    return GovernanceService(world.repo, world.repo.for_tenant(ctx), ctx, TenantState(), world.services, Redactor())


def test_ticket_system_failure_does_not_undo_the_close_and_is_retried(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake)
    fake.fail_updates = True
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    assert _get(world, cr["id"]).json()["state"] == "applied"
    assert "governance.ticket_update_failed" in audit_actions(world) and fake.updates == []
    assert "governance.ticket_updated" not in audit_actions(world)
    assert _get(world, cr["id"], "/evidence").status_code == 200
    # GET never retries: it is read-only
    assert _get(world, cr["id"]).status_code == 200 and fake.updates == []
    # a later finalize (worker hook) retries the update until it succeeds, then stops
    service = _service(world)
    assert service.finalize(cr["id"]).state == ChangeRequestState.applied and fake.updates == []
    fake.fail_updates = False
    service.finalize(cr["id"])
    service.finalize(cr["id"])
    assert [(n, o.status) for n, o in fake.updates] == [("CHG1", "applied")]
    assert audit_actions(world).count("governance.ticket_updated") == 1


def test_get_is_read_only_for_a_run_that_ended_without_the_apply_route(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake)
    repo = world.repo.for_tenant(ctx_for(world))
    plan = repo.runs.get(run["id"])
    apply_run = repo.runs.create(plan.blueprint_id, RunAction.apply, plan_run_id=plan.id)
    repo.change_requests.update(cr["id"], apply_run_id=apply_run.id)
    repo.runs.transition(apply_run.id, RunStatus.running)
    repo.runs.transition(apply_run.id, RunStatus.succeeded)
    for role in ("viewer", "admin"):
        assert _get(world, cr["id"], role=role).json()["state"] == "open"
        assert _get(world, cr["id"], "/evidence", role=role).status_code == 404
    assert repo.evidence.get_for(cr["id"]) is None and fake.updates == []
    assert _service(world).finalize(cr["id"]).state == ChangeRequestState.applied
    assert _get(world, cr["id"], "/evidence").status_code == 200 and len(fake.updates) == 1


def test_break_glass_completion_is_audited_and_notified(world, clock, switch) -> None:
    fake = FakeServiceNow()
    notifier = RecordingNotifier()
    env, run, cr = _production(world, fake)
    world.services.notifier = notifier
    assert (
        world.client.post(
            f"/v1/change-requests/{cr['id']}/break-glass", json={"reason": "outage"}, headers=world.headers("a")
        ).status_code
        == 200
    )
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202
    assert [e for e, _ in notifier.events] == ["break_glass", "break_glass.apply", "break_glass.completed"]
    assert notifier.events[-1][1]["outcome"] == "applied"
    events = world.repo.for_tenant(ctx_for(world)).audit.list("change_request", cr["id"])
    assert [e.metadata.get("phase") for e in events if e.action == "break_glass"] == [None, "completed"]


def test_evidence_is_404_for_a_change_request_without_an_apply_run(world, clock, switch) -> None:
    fake = FakeServiceNow()
    env, run, cr = _production(world, fake)
    assert _get(world, cr["id"]).json()["state"] == "open"
    assert _get(world, cr["id"], "/evidence").status_code == 404
    repo = world.repo.for_tenant(ctx_for(world))
    assert repo.evidence.get_for(cr["id"]) is None
