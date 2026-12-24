"""``POST /v1/environments/{id}/state-backend/replace``: admin only, audited, refused while runs are active."""
from __future__ import annotations

import pytest
from repo_world import world  # noqa: F401  (memory and PostgreSQL)
from test_v1_state_backends_isolation import CONFIG, FakeStorage, _ctx, _inprocess, _put, _setup

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.dependencies import get_job_queue
from dpe_store.models import RunStatus
from dpe_worker import InMemoryJobQueue

OTHER = {"bucket": "other-state", "lock_table": "other-locks", "region": "eu-west-1"}


def _replace(world, ids: dict, tenant: str = "a", role: str = "admin", env: str | None = None, **overrides):
    body = {"strategy": "tenant_account", "account_id": ids["account"], "config": dict(OTHER), **overrides}
    return world.client.post(f"/v1/environments/{env or ids['env']}/state-backend/replace", json=body,
                             headers=world.headers(tenant, role))


def _active_backend(world, ids: dict) -> dict:
    backend = _put(world, ids).json()
    verified = world.client.post(f"/v1/accounts/{ids['account']}/verify", headers=world.headers("a"))
    assert verified.json()["status"] == "active"
    _inprocess(world, FakeStorage())
    assert world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a")).status_code == 200
    world.client.app.dependency_overrides[get_job_queue] = lambda: InMemoryJobQueue(world.repo)
    return backend


def _plan(world, ids: dict, version_of: dict | None = None):
    h = world.headers("a")
    project = world.repo.for_tenant(_ctx(world)).environments.get(ids["env"]).project_id
    bp = world.client.post("/v1/blueprints", headers=h, json={
        "project_id": project, "environment_id": ids["env"], "components": [{"type": "kafka", "mode": "managed"}]})
    assert bp.status_code == 201, bp.text
    return world.client.post("/v1/deployments/plan", headers=h, json={
        "blueprint_id": bp.json()["id"], "blueprint_version": bp.json()["version"]})


def _audit(world, tenant: str = "a") -> list:
    ctx = TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin, TenantStatus.active)
    return world.repo.for_tenant(ctx).audit.list()


def test_replace_resets_the_backend_to_pending_and_audits_it(world) -> None:
    ids = _setup(world)
    backend = _active_backend(world, ids)
    resp = _replace(world, ids)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == backend["id"] and body["status"] == "pending" and body["verified_at"] is None
    assert body["config"] == OTHER
    got = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=world.headers("a", "builder"))
    assert got.json()["config"] == OTHER and got.json()["status"] == "pending"
    events = [e for e in _audit(world) if e.action == "state_backend.replaced"]
    assert len(events) == 1 and events[0].resource_id == backend["id"] and events[0].actor_id == "a-admin"
    assert events[0].metadata["old_strategy"] == events[0].metadata["new_strategy"] == "tenant_account"
    assert "other-state" not in str(events[0].metadata)


def test_plan_is_refused_until_the_new_backend_is_verified(world) -> None:
    ids = _setup(world)
    backend = _active_backend(world, ids)
    assert _plan(world, ids).status_code == 202
    for run in world.repo.for_tenant(_ctx(world)).runs.list(ids["env"]):
        world.repo.for_tenant(_ctx(world)).runs.transition(run.id, RunStatus.running)
        world.repo.for_tenant(_ctx(world)).runs.transition(run.id, RunStatus.succeeded)
    assert _replace(world, ids).status_code == 200
    refused = _plan(world, ids)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "state_backend_not_active"
    verify = world.client.post(f"/v1/state-backends/{backend['id']}/verify", headers=world.headers("a"))
    assert verify.status_code == 200 and verify.json()["status"] == "active"
    assert _plan(world, ids).status_code == 202


def test_identical_strategy_and_config_is_a_no_op(world) -> None:
    ids = _setup(world)
    backend = _active_backend(world, ids)
    resp = _replace(world, ids, config=dict(CONFIG))
    assert resp.status_code == 200 and resp.json()["status"] == "active" and resp.json()["id"] == backend["id"]
    assert not [e for e in _audit(world) if e.action == "state_backend.replaced"]


def test_a_queued_run_blocks_the_replacement(world) -> None:
    ids = _setup(world)
    _active_backend(world, ids)
    assert _plan(world, ids).status_code == 202
    resp = _replace(world, ids)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "runs_in_progress"
    assert world.client.get(f"/v1/environments/{ids['env']}/state-backend",
                            headers=world.headers("a", "builder")).json()["config"] == CONFIG
    assert not [e for e in _audit(world) if e.action == "state_backend.replaced"]


def test_a_running_run_blocks_and_a_terminal_run_does_not(world) -> None:
    ids = _setup(world)
    _active_backend(world, ids)
    run_id = _plan(world, ids).json()["id"]
    t = world.repo.for_tenant(_ctx(world))
    t.runs.transition(run_id, RunStatus.running)
    assert _replace(world, ids).status_code == 409
    t.runs.transition(run_id, RunStatus.succeeded)
    assert _replace(world, ids).status_code == 200


def test_without_a_backend_the_caller_is_sent_to_put(world) -> None:
    ids = _setup(world)
    resp = _replace(world, ids)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "state_backend_not_set"


def test_only_an_admin_may_replace(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    for role in ("builder", "approver", "viewer"):
        denied = _replace(world, ids, role=role)
        assert denied.status_code == 403 and denied.json()["detail"] == "insufficient_role"


def test_a_body_tenant_that_differs_from_the_credential_is_403(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    assert _replace(world, ids, tenant_id=world.tenant_ids["b"]).status_code == 403


def test_another_tenants_environment_looks_like_a_missing_one(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    missing = _replace(world, ids, tenant="b", env="nope")
    other = _replace(world, ids, tenant="b")
    assert other.status_code == 404 and other.json() == missing.json()
    got = world.client.get(f"/v1/environments/{ids['env']}/state-backend", headers=world.headers("a", "builder"))
    assert got.json()["config"] == CONFIG
    assert not [e for e in _audit(world, "b") if e.action == "state_backend.replaced"]


def test_a_suspended_tenant_cannot_replace(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = _replace(world, ids)
    assert resp.status_code == 403 and resp.json()["detail"] == "tenant_suspended"


def test_account_mismatch_and_secret_looking_config_are_refused(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    assert _replace(world, ids, account_id="some-other-account").status_code == 409
    bad = _replace(world, ids, config={"bucket": "b", "password": "unit-test-placeholder-value"})
    assert bad.status_code == 422 and "unit-test-placeholder-value" not in bad.text


def test_audit_of_the_replacement_is_tenant_filtered(world) -> None:
    ids = _setup(world)
    _put(world, ids)
    assert _replace(world, ids).status_code == 200
    assert [e.action for e in _audit(world, "a")].count("state_backend.replaced") == 1
    assert "state_backend.replaced" not in [e.action for e in _audit(world, "b")]


@pytest.mark.parametrize("role", ["viewer"])
def test_the_read_route_is_unchanged_for_other_roles(world, role) -> None:
    ids = _setup(world)
    _put(world, ids)
    assert world.client.get(f"/v1/environments/{ids['env']}/state-backend",
                            headers=world.headers("a", role)).status_code == 403
