"""Policy gating of approval (task 6.3)."""
from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS, build_app, open_repo
from dpe.tenancy import ActorType, Role
from dpe_api.dependencies import get_runner, get_tenant_state
from dpe_api.policy import PolicySeverity
from dpe_api.policy_engine import (DEFAULT_RULES, RULES_BY_ID, DefaultPolicyNotOverridable, Subject, evaluate,
                                   first_blocking, validate_overrides)
from dpe_store.models import ConnectionStatus, EnvironmentType, RunAction, RunStatus, SecretRef

RANK = {PolicySeverity.info: 0, PolicySeverity.warning: 1, PolicySeverity.blocking: 2}
ENV_TYPES = ["development", "staging", "production", "prod", "test"]
SECRET_KEYS = ["password", "db_token", "api_secret", "access_key", "client_secret"]
NETWORK_KEYS = ["vpc_id", "subnet_id", "security_group", "network_name", "sg_ref"]
PLACEHOLDERS = ["placeholder", "PLACEHOLDER-subnet", "tbd", "changeme", "example"]
REAL_VALUES = ["vpc-0a1b2c", "10.0.0.0/24", "unit-test-net"]
SECRET_REF = {"backend": "aws-secretsmanager", "name": "dpe/unit-test", "scope": "tenant-x"}

setting_values = st.one_of(
    st.sampled_from(PLACEHOLDERS + REAL_VALUES),
    st.just(SECRET_REF),
)
settings_maps = st.dictionaries(st.sampled_from(SECRET_KEYS + NETWORK_KEYS + ["region", "size"]), setting_values,
                                max_size=4)
components_st = st.lists(
    st.fixed_dictionaries({"type": st.sampled_from(["kafka", "rdbms", "search", "observability", "compute"]),
                           "settings": settings_maps}), max_size=3)
constraints_st = st.one_of(
    st.just({}),
    st.builds(lambda enabled: {"observability": {"enabled": enabled}}, st.booleans()),
    st.builds(lambda value: {"network": {"vpc_id": value}}, st.sampled_from(PLACEHOLDERS + REAL_VALUES)),
)
subjects = st.builds(Subject, components_st, constraints_st, st.sampled_from(ENV_TYPES),
                     st.sampled_from(list(ActorType)))


@st.composite
def tightening_overrides(draw):
    """Overrides that only raise a rule's severity, or leave the rule enabled."""
    overrides = {}
    for rule in DEFAULT_RULES:
        if draw(st.booleans()):
            floor = RANK[rule.severity]
            choices = [s for s in PolicySeverity if RANK[s] >= floor]
            override = {"severity": draw(st.sampled_from(choices))}
            if draw(st.booleans()):
                override["enabled"] = True
            overrides[rule.id] = override
    return overrides


def _by_rule(results: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for result in results:
        grouped.setdefault(result["rule_id"], []).append(result)
    return grouped


def _passed(results: list[dict]) -> bool:
    return all(r["passed"] for r in results)


def _worst(results: list[dict]) -> int:
    return max((RANK[PolicySeverity(r["severity"])] for r in results if not r["passed"]), default=-1)


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(subject=subjects, overrides=tightening_overrides())
def test_tightening_overrides_give_a_superset_of_the_default_results(subject, overrides):
    validate_overrides(overrides)  # the generator stays inside what tenants may do
    default = _by_rule(evaluate(subject))
    tightened = _by_rule(evaluate(subject, overrides))
    assert set(default) <= set(tightened)
    for rule_id, base in default.items():
        merged = tightened[rule_id]
        assert (not _passed(base)) <= (not _passed(merged)), rule_id  # a failure never turns into a pass
        assert _worst(merged) >= _worst(base), rule_id  # severity never drops
    if first_blocking(evaluate(subject)) is not None:
        assert first_blocking(evaluate(subject, overrides)) is not None


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(subject=subjects, overrides=tightening_overrides())
def test_every_failure_carries_a_rule_id_and_a_remediation(subject, overrides):
    for results in (evaluate(subject), evaluate(subject, overrides)):
        assert {r["rule_id"] for r in results} <= set(RULES_BY_ID)
        for result in results:
            assert result["rule_id"]
            if not result["passed"]:
                assert result["remediation"].strip() and result["message"].strip()
                assert result["severity"] in {s.value for s in PolicySeverity}


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(subject=subjects, overrides=tightening_overrides(), disabled=st.sampled_from(sorted(RULES_BY_ID)))
def test_disabling_a_default_rule_is_rejected_and_ignored_at_evaluation(subject, overrides, disabled):
    overrides = {**overrides, disabled: {"enabled": False}}
    with pytest.raises(DefaultPolicyNotOverridable):
        validate_overrides(overrides)
    # Defense in depth: an override that reached storage anyway does not remove any default result.
    assert set(_by_rule(evaluate(subject))) <= set(_by_rule(evaluate(subject, overrides)))
    assert _worst(evaluate(subject, overrides)) >= _worst(evaluate(subject))


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(subject=subjects, rule_id=st.sampled_from(sorted(RULES_BY_ID)), severity=st.sampled_from(list(PolicySeverity)))
def test_lowering_a_default_severity_is_rejected_and_ignored_at_evaluation(subject, rule_id, severity):
    override = {rule_id: {"severity": severity}}
    if RANK[severity] < RANK[RULES_BY_ID[rule_id].severity]:
        with pytest.raises(DefaultPolicyNotOverridable):
            validate_overrides(override)
    else:
        validate_overrides(override)
    assert _worst(evaluate(subject, override)) >= _worst(evaluate(subject))


def test_non_overridable_rules_cannot_be_disabled_or_loosened():
    for rule in DEFAULT_RULES:
        if rule.non_overridable:
            with pytest.raises(ValueError):
                validate_overrides({rule.id: {"enabled": False}})
        if rule.severity != PolicySeverity.info:
            with pytest.raises(ValueError):
                validate_overrides({rule.id: {"severity": PolicySeverity.info}})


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
        tenant = harness.add_tenant()
        yield harness, tenant
    patch.undo()


def _environment(harness, tenant: str, env_type: str):
    tenant_repo = harness.repo.for_tenant(harness.ctx(tenant))
    project = tenant_repo.projects.create("unit-test-project")
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/unit-test", scope=tenant)
    conn = tenant_repo.connections.create("aws", "unit-test-conn", ref)
    tenant_repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = tenant_repo.accounts.create("aws", "000000000000", conn.id)
    tenant_repo.accounts.set_status(account.id, ConnectionStatus.active)
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType(env_type), account_id=account.id)
    return project.id, env.id


def _succeeded_plan(harness, tenant: str, results: list[dict] | None):
    """A succeeded plan run built directly through the repository, with ``results`` stored (or nothing)."""
    tenant_repo = harness.repo.for_tenant(harness.ctx(tenant, Role.builder))
    project = tenant_repo.projects.create("unit-test-project")
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [{"type": "kafka", "mode": "managed"}])
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    tenant_repo.runs.transition(run.id, RunStatus.running)
    tenant_repo.runs.transition(run.id, RunStatus.succeeded)
    if results is not None:
        get_tenant_state(harness.repo).set_evaluation(tenant, run.id, results)
    return run.id, tenant_repo


def _result(rule_id: str, passed: bool, severity: PolicySeverity) -> dict:
    return {"rule_id": rule_id, "severity": severity.value, "passed": passed,
            "message": "" if passed else f"{rule_id} failed", "remediation": "" if passed else f"fix {rule_id}"}


stored_results = st.lists(
    st.builds(_result, st.sampled_from(sorted(RULES_BY_ID)), st.booleans(), st.sampled_from(list(PolicySeverity))),
    max_size=5)


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(results=st.one_of(st.none(), stored_results), role=st.sampled_from([Role.approver, Role.admin]))
def test_approval_needs_a_stored_evaluation_without_blocking_failures(world, results, role):
    harness, tenant = world
    run_id, tenant_repo = _succeeded_plan(harness, tenant, results)
    resp = harness.client.post(f"/v1/deployments/{run_id}/approve", json={}, headers=harness.headers(tenant, role))
    stored = tenant_repo.approvals.list(run_id)
    if results is None:
        assert resp.status_code == 409 and resp.json()["detail"]["code"] == "policy_evaluation_missing"
        assert stored == []
        return
    blocking = first_blocking(results)
    if blocking is not None:
        detail = resp.json()["detail"]
        assert resp.status_code == 409 and detail["code"] == "policy_blocking"
        assert detail["rule_id"] == blocking["rule_id"] and detail["remediation"] == blocking["remediation"]
        assert detail["rule_id"] and detail["remediation"]
        assert stored == []
    else:
        assert resp.status_code == 200, resp.text
        assert resp.json()["decision"] == "approved" and resp.json()["run_id"] == run_id
        assert [a.decision.value for a in stored] == ["approved"]
    # Rejecting is never gated by policy.
    reject = harness.client.post(f"/v1/deployments/{run_id}/reject", json={}, headers=harness.headers(tenant, role))
    assert reject.status_code == 200


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@PROPERTY_SETTINGS
@given(env_type=st.sampled_from(["development", "staging", "production"]), components=components_st,
       constraints=constraints_st, overrides=tightening_overrides())
def test_a_planned_blueprint_is_approved_only_when_its_own_evaluation_has_no_blocking_failure(
        world, env_type, components, constraints, overrides):
    """End to end: the evaluation stored by the plan route is the one that gates the approval."""
    harness, tenant = world
    # Plaintext secrets are refused when the blueprint is saved, so drop them; the rest goes through the plan.
    components = [{**c, "settings": {k: v for k, v in c["settings"].items() if k not in SECRET_KEYS}}
                  for c in components]
    project_id, env_id = _environment(harness, tenant, env_type)
    client, admin = harness.client, harness.headers(tenant, Role.admin)
    put = client.put("/v1/policies", headers=admin,
                     json=[{"id": rid, "severity": o["severity"].value} for rid, o in overrides.items()])
    assert put.status_code == 200, put.text
    saved = client.post("/v1/blueprints", headers=admin, json={
        "project_id": project_id, "environment_id": env_id,
        "components": [{**c, "mode": "managed"} for c in components], "constraints": constraints})
    assert saved.status_code == 201, saved.text
    blueprint = saved.json()
    planned = client.post("/v1/deployments/plan", headers=admin,
                          json={"blueprint_id": blueprint["id"], "blueprint_version": blueprint["version"]})
    assert planned.status_code == 202, planned.text
    run_id = planned.json()["id"]
    assert client.get(f"/v1/deployments/{run_id}", headers=admin).json()["status"] == "succeeded"
    policy_overrides = {rid: {"severity": o["severity"]} for rid, o in overrides.items()}
    subject = Subject(blueprint["components"], blueprint["constraints"], env_type, ActorType.user)
    expected = first_blocking(evaluate(subject, policy_overrides))
    resp = client.post(f"/v1/deployments/{run_id}/approve", json={}, headers=harness.headers(tenant, Role.approver))
    if expected is None:
        assert resp.status_code == 200, resp.text
    else:
        detail = resp.json()["detail"]
        assert resp.status_code == 409 and detail["code"] == "policy_blocking", json.dumps(detail)
        assert detail["rule_id"] == expected["rule_id"] and detail["remediation"]


# Feature: dpe-multitenant-platform, Property 17: Policy gating of approval
@pytest.mark.parametrize("rule_id", sorted(RULES_BY_ID))
def test_put_policies_rejects_disabling_or_lowering_a_default_rule(world, rule_id):
    harness, tenant = world
    admin = harness.headers(tenant, Role.admin)
    disable = harness.client.put("/v1/policies", headers=admin,
                                 json=[{"id": rule_id, "rule": {"enabled": False}}])
    assert disable.status_code == 422
    assert disable.json()["detail"] == {"code": "default_policy_not_overridable", "rule_id": rule_id,
                                        "message": f"policy {rule_id} cannot be disabled"}
    if RULES_BY_ID[rule_id].severity != PolicySeverity.info:
        lower = harness.client.put("/v1/policies", headers=admin, json=[{"id": rule_id, "severity": "info"}])
        assert lower.status_code == 422 and lower.json()["detail"]["code"] == "default_policy_not_overridable"
    listed = {p["id"]: p for p in harness.client.get("/v1/policies", headers=admin).json()}
    assert listed[rule_id]["rule"]["enabled"] is True
