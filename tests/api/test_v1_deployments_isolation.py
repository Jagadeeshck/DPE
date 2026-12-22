from __future__ import annotations
import pytest
from dpe.tenancy import Role, TenantContext
from dpe_api.dependencies import get_runner
from dpe_store.models import EnvironmentType, ConnectionStatus, RunAction, SecretRef


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        self.calls.append({"plan_only": plan_only})
        return {"outputs": {"db_password": "unit-test-placeholder", "endpoint": "db.internal"}}


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DPE_WORK_ROOT", str(tmp_path))


@pytest.fixture
def runner(world) -> FakeRunner:
    fake = FakeRunner()
    world.client.app.dependency_overrides[get_runner] = lambda: fake
    return fake


def _ctx(world, tenant: str) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)


def _setup(world, tenant: str = "a", with_account: bool = True, env_type=EnvironmentType.development) -> dict:
    repo = world.repo.for_tenant(_ctx(world, tenant))
    project = repo.projects.create("p")
    account_id = None
    if with_account:
        ref = SecretRef(backend="aws-secretsmanager", name="dpe/conn", scope=world.tenant_ids[tenant])
        conn = repo.connections.create("aws", "conn", ref)
        repo.connections.set_status(conn.id, ConnectionStatus.active)
        account = repo.accounts.create("aws", "111122223333", conn.id)
        repo.accounts.set_status(account.id, ConnectionStatus.active)
        account_id = account.id
    env = repo.environments.create(project.id, "env", env_type, account_id=account_id)
    return {"project": project.id, "env": env.id}


def _blueprint(world, ids: dict, tenant: str = "a", components=None, constraints=None) -> dict:
    body = {"project_id": ids["project"], "environment_id": ids["env"],
            "components": components if components is not None else [{"type": "kafka", "mode": "managed"}],
            "constraints": constraints or {}}
    resp = world.client.post("/v1/blueprints", json=body, headers=world.headers(tenant))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _plan(world, bp: dict, tenant: str = "a", role: str = "admin"):
    return world.client.post("/v1/deployments/plan", headers=world.headers(tenant, role),
                             json={"blueprint_id": bp["id"], "blueprint_version": bp["version"]})


def _planned(world, tenant: str = "a", **kwargs) -> tuple[dict, dict]:
    ids = _setup(world, tenant)
    bp = _blueprint(world, ids, tenant, **kwargs)
    resp = _plan(world, bp, tenant)
    assert resp.status_code == 202, resp.text
    return bp, resp.json()


def _approve(world, run_id: str, tenant: str = "a", role: str = "approver", **body):
    return world.client.post(f"/v1/deployments/{run_id}/approve", json=body, headers=world.headers(tenant, role))


def _change(world, action: str, run: dict, version: int, tenant: str = "a"):
    return world.client.post(f"/v1/deployments/{action}", headers=world.headers(tenant),
                             json={"plan_run_id": run["id"], "blueprint_version": version})


def test_cross_tenant_run_access_looks_missing(world, runner) -> None:
    _, run = _planned(world, "a")
    h = world.headers("b")
    c = world.client
    for method, path in (("get", ""), ("post", "/cancel"), ("post", "/approve"), ("post", "/reject"),
                         ("get", "/logs")):
        other = getattr(c, method)(f"/v1/deployments/{run['id']}{path}", headers=h)
        missing = getattr(c, method)(f"/v1/deployments/nope{path}", headers=h)
        assert other.status_code == 404 and other.json() == missing.json(), path
    assert c.get(f"/v1/blueprints/{_planned_bp_id(world)}/versions", headers=h).status_code == 404


def _planned_bp_id(world) -> str:
    ids = _setup(world, "a")
    return _blueprint(world, ids, "a")["id"]


def test_cross_tenant_plan_and_apply_look_missing(world, runner) -> None:
    bp, run = _planned(world, "a")
    assert _plan(world, bp, "b").status_code == 404
    assert _change(world, "apply", run, bp["version"], "b").status_code == 404


def test_body_tenant_mismatch_is_403(world, runner) -> None:
    ids = _setup(world)
    bp = _blueprint(world, ids)
    other = world.tenant_ids["b"]
    r = world.client.post("/v1/deployments/plan", headers=world.headers("a"), json={
        "blueprint_id": bp["id"], "blueprint_version": 1, "tenant_id": other})
    assert r.status_code == 403
    r = world.client.post("/v1/blueprints", headers=world.headers("a"), json={
        "project_id": ids["project"], "environment_id": ids["env"], "components": [], "tenant_id": other})
    assert r.status_code == 403


def test_suspended_tenant_cannot_plan_but_can_read(world, runner) -> None:
    bp, run = _planned(world, "a")
    world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    denied = _plan(world, bp)
    assert denied.status_code == 403 and denied.json() == {"detail": "tenant_suspended"}
    assert world.client.get(f"/v1/deployments/{run['id']}", headers=world.headers("a")).status_code == 200


def test_plan_runs_and_stores_cost_usage_and_policy(world, runner) -> None:
    _, run = _planned(world)
    got = world.client.get(f"/v1/deployments/{run['id']}", headers=world.headers("a")).json()
    assert got["status"] == "succeeded" and runner.calls == [{"plan_only": True}]
    assert got["outputs"]["cost_estimate"]["monthly_usd"] == 450.0
    assert {r["rule_id"] for r in got["policy_results"]} >= {"PLAINTEXT_SECRET"}
    logs = world.client.get(f"/v1/deployments/{run['id']}/logs", headers=world.headers("a")).json()
    assert [line["seq"] for line in logs] == list(range(1, len(logs) + 1)) and len(logs) >= 2
    usage = world.client.get("/v1/usage", headers=world.headers("a")).json()
    assert usage["totals"]["run.plan"] == 1


def test_plan_without_active_account_is_account_mismatch(world, runner) -> None:
    ids = _setup(world, with_account=False)
    resp = _plan(world, _blueprint(world, ids))
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "account_mismatch"


def test_plan_with_other_account_id_is_account_mismatch(world, runner) -> None:
    ids = _setup(world)
    bp = _blueprint(world, ids)
    resp = world.client.post("/v1/deployments/plan", headers=world.headers("a"), json={
        "blueprint_id": bp["id"], "blueprint_version": 1, "account_id": "not-the-bound-account"})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "account_mismatch"


def test_outputs_redact_sensitive_keys(world, runner) -> None:
    _, run = _planned(world)
    outputs = world.client.get(f"/v1/deployments/{run['id']}", headers=world.headers("a")).json()["outputs"]
    assert outputs["db_password"] == "[REDACTED]" and outputs["endpoint"] == "db.internal"


def test_blueprint_response_masks_plaintext_secret_values(world, runner) -> None:
    ids = _setup(world)
    component = {"type": "relational", "mode": "managed", "settings": {"admin_password": "unit-test-placeholder"}}
    stored = world.repo.for_tenant(_ctx(world, "a")).blueprints.create_version(ids["project"], ids["env"], [component])
    got = world.client.get(f"/v1/blueprints/{stored.id}/versions", headers=world.headers("a")).json()
    assert got[0]["components"][0]["settings"]["admin_password"] == "[REDACTED]"


def test_apply_requires_matching_approval(world, runner) -> None:
    bp, run = _planned(world)
    v = bp["version"]
    first = _change(world, "apply", run, v)
    assert first.status_code == 409 and first.json()["detail"]["code"] == "approval_required"
    assert _approve(world, run["id"], type="destroy").status_code == 200
    wrong_type = _change(world, "apply", run, v)
    assert wrong_type.status_code == 409 and wrong_type.json()["detail"]["code"] == "approval_required"
    assert _approve(world, run["id"]).status_code == 200
    ok = _change(world, "apply", run, v)
    assert ok.status_code == 202 and ok.json()["plan_run_id"] == run["id"]
    assert runner.calls[-1] == {"plan_only": False}


def test_approval_of_another_plan_does_not_apply(world, runner) -> None:
    ids = _setup(world)
    bp = _blueprint(world, ids)
    run1 = _plan(world, bp).json()
    run2 = _plan(world, bp).json()
    assert _approve(world, run1["id"]).status_code == 200
    other = _change(world, "apply", run2, bp["version"])
    assert other.status_code == 409 and other.json()["detail"]["code"] == "approval_required"


def test_stale_blueprint_version_is_plan_stale(world, runner) -> None:
    ids = _setup(world)
    bp = _blueprint(world, ids)
    run = _plan(world, bp).json()
    assert _approve(world, run["id"]).status_code == 200
    bp2 = _blueprint(world, ids)
    assert bp2["version"] == 2
    stale = _change(world, "apply", run, bp2["version"])
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "plan_stale"


def test_destroy_needs_its_own_destroy_approval(world, runner) -> None:
    bp, run = _planned(world)
    assert _approve(world, run["id"]).status_code == 200
    denied = _change(world, "destroy", run, bp["version"])
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == "approval_required"
    assert _approve(world, run["id"], type="destroy").status_code == 200
    ok = _change(world, "destroy", run, bp["version"])
    assert ok.status_code == 202 and ok.json()["action"] == "destroy"


def test_blocking_policy_blocks_approval_with_rule_and_remediation(world, runner) -> None:
    secret_component = {"type": "relational", "mode": "managed",
                        "settings": {"admin_password": "unit-test-placeholder"}}
    ids = _setup(world)
    tenant_repo = world.repo.for_tenant(_ctx(world, "a"))
    bp = tenant_repo.blueprints.create_version(ids["project"], ids["env"], [secret_component])
    run = _plan(world, {"id": bp.id, "version": bp.version}).json()
    resp = _approve(world, run["id"])
    detail = resp.json()["detail"]
    assert resp.status_code == 409 and detail["rule_id"] == "PLAINTEXT_SECRET" and detail["remediation"]


def test_separation_of_duties_rejects_requester(world, runner) -> None:
    world.repo.platform.tenants.get(world.tenant_ids["a"]).settings["separation_of_duties"] = True
    _, run = _planned(world)
    own = _approve(world, run["id"], role="admin")
    assert own.status_code == 403 and own.json() == {"detail": "separation_of_duties"}
    assert _approve(world, run["id"], role="approver").status_code == 200


def test_builder_and_viewer_cannot_approve(world, runner) -> None:
    _, run = _planned(world)
    assert _approve(world, run["id"], role="builder").status_code == 403
    assert _approve(world, run["id"], role="viewer").status_code == 403


def test_reject_records_rejection_and_does_not_allow_apply(world, runner) -> None:
    bp, run = _planned(world)
    rejected = world.client.post(f"/v1/deployments/{run['id']}/reject", json={"comment": "no"},
                                 headers=world.headers("a", "approver"))
    assert rejected.status_code == 200 and rejected.json()["decision"] == "rejected"
    assert _change(world, "apply", run, bp["version"]).json()["detail"]["code"] == "approval_required"


def test_cancel_queued_run_then_terminal_is_conflict(world, runner) -> None:
    ids = _setup(world)
    bp = _blueprint(world, ids)
    repo = world.repo.for_tenant(_ctx(world, "a"))
    queued = repo.runs.create(bp["id"], RunAction.plan)
    h = world.headers("a")
    ok = world.client.post(f"/v1/deployments/{queued.id}/cancel", headers=h)
    assert ok.status_code == 200 and ok.json()["status"] == "cancelled"
    again = world.client.post(f"/v1/deployments/{queued.id}/cancel", headers=h)
    assert again.status_code == 409


def test_failing_runner_marks_run_failed_with_redacted_error(world) -> None:
    def boom(**_):
        raise RuntimeError("boom")
    world.client.app.dependency_overrides[get_runner] = lambda: boom
    _, run = _planned(world)
    got = world.client.get(f"/v1/deployments/{run['id']}", headers=world.headers("a")).json()
    assert got["status"] == "failed" and got["error"] == "boom"


def test_policies_admin_only_and_tighten_only(world) -> None:
    c = world.client
    assert c.get("/v1/policies", headers=world.headers("a", "builder")).status_code == 403
    assert c.put("/v1/policies", json=[], headers=world.headers("a", "builder")).status_code == 403
    loosen = c.put("/v1/policies", headers=world.headers("a"), json=[
        {"id": "PLAINTEXT_SECRET", "severity": "blocking", "rule": {"enabled": False}}])
    assert loosen.status_code == 422
    ok = c.put("/v1/policies", headers=world.headers("a"), json=[
        {"id": "AGENT_APPLY_REQUIRES_HUMAN_APPROVAL", "severity": "blocking", "rule": {}}])
    assert ok.status_code == 200
    other = c.get("/v1/policies", headers=world.headers("b")).json()
    assert {p["id"]: p["scope"] for p in other}["AGENT_APPLY_REQUIRES_HUMAN_APPROVAL"] == "default"


def test_policy_evaluate_unknown_or_foreign_environment_is_404(world) -> None:
    ids = _setup(world, "a")
    body = {"environment_id": ids["env"], "components": []}
    assert world.client.post("/v1/policies/evaluate", json=body, headers=world.headers("a")).status_code == 200
    assert world.client.post("/v1/policies/evaluate", json=body, headers=world.headers("b")).status_code == 404


def test_blueprint_with_plaintext_secret_is_rejected_422(world) -> None:
    ids = _setup(world)
    component = {"type": "relational", "settings": {"admin_password": "unit-test-placeholder"}}
    resp = world.client.post("/v1/blueprints", headers=world.headers("a"), json={
        "project_id": ids["project"], "environment_id": ids["env"], "components": [component]})
    assert resp.status_code == 422 and resp.json()["detail"]["rule_id"] == "PLAINTEXT_SECRET"
    assert "unit-test-placeholder" not in resp.text
    ref = {"type": "relational", "settings": {"admin_password": {"backend": "aws-secretsmanager", "name": "x"}}}
    ok = world.client.post("/v1/blueprints", headers=world.headers("a"), json={
        "project_id": ids["project"], "environment_id": ids["env"], "components": [ref]})
    assert ok.status_code == 201


def test_approval_without_stored_evaluation_is_blocked(world, runner) -> None:
    from dpe_api.dependencies import get_tenant_state
    _, run = _planned(world)
    get_tenant_state(world.repo)._evaluations.clear()
    resp = _approve(world, run["id"])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "policy_evaluation_missing"


def test_apply_respects_concurrent_runs_quota(world, runner) -> None:
    bp, run = _planned(world)
    assert _approve(world, run["id"]).status_code == 200
    world.client.put("/v1/quotas", headers=world.headers("a"), json={"name": "concurrent_runs", "limit": 0})
    over = _change(world, "apply", run, bp["version"])
    assert over.status_code == 429 and over.json()["detail"]["quota"] == "concurrent_runs"


def test_default_tenant_cannot_be_suspended(world) -> None:
    resp = world.client.post("/v1/tenants/default/suspend", headers=world.headers("default"))
    assert resp.status_code in (404, 409)
    from dpe.tenancy import DEFAULT_TENANT_ID
    resp = world.client.post(f"/v1/tenants/{DEFAULT_TENANT_ID}/suspend", headers=world.headers("default"))
    assert resp.status_code == 409
