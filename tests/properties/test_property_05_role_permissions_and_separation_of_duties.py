"""Authorization: role-permission matrix on every guarded route, and separation of duties (task 3.6)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import (
    BACKENDS,
    PROPERTY_SETTINGS,
    ApiHarness,
    build_app,
    detail_of,
    fill_path,
    open_repo,
    send,
    v1_routes,
)
from dpe.tenancy import Role
from dpe_api.dependencies import get_tenant_state
from dpe_api.guards import PERMISSIONS, Permission
from dpe_store.models import EnvironmentType, RunAction, RunStatus

# docs/contracts/tenancy.md, "Permission matrix (v1)", written out as data.
CONTRACT_MATRIX = {
    "read": {"viewer", "builder", "approver", "admin"},
    "write": {"builder", "approver", "admin"},
    "approve": {"approver", "admin"},
    "admin": {"admin"},
}

placeholders = st.text(st.characters(whitelist_categories=("Ll", "Nd")), min_size=1, max_size=12)


@pytest.fixture(scope="module", params=BACKENDS)
def harness(request):
    with open_repo(request.param) as repo:
        built = build_app(repo)
        built.default_tenant = built.add_default_tenant()
        yield built


def test_permissions_equal_the_contract_matrix():
    assert {p.value: {r.value for r in roles} for p, roles in PERMISSIONS.items()} == CONTRACT_MATRIX
    assert {p.value for p in Permission} == set(CONTRACT_MATRIX)


def test_introspection_finds_a_guard_on_every_v1_route_except_me(harness):
    routes = v1_routes(harness.app)
    assert len(routes) > 30
    assert {p for _, _, _, perms in routes for p in perms} == set(Permission)
    assert [(m, path) for m, path, _, perms in routes if not perms] == [("GET", "/v1/me")]


# Feature: dpe-multitenant-platform, Property 5: Role permissions and separation of duties
@PROPERTY_SETTINGS
@given(role=st.sampled_from(list(Role)), placeholder=placeholders)
def test_a_role_passes_the_guard_of_every_route_if_and_only_if_the_matrix_allows_it(harness, role, placeholder):
    """The drawn role against every /v1 route, in the default (platform operator) tenant so no second rule applies."""
    tenant_id = harness.default_tenant
    ids = {"tenant_id": tenant_id}
    checked = 0
    for method, path, _, permissions in v1_routes(harness.app):
        if not permissions:
            continue
        allowed = all(role in PERMISSIONS[p] for p in permissions)
        resp = send(harness.client, method, fill_path(path, ids, placeholder), harness.headers(tenant_id, role))
        denied = resp.status_code == 403 and detail_of(resp) == "insufficient_role"
        assert denied is (not allowed), (role.value, method, path, resp.status_code, resp.text)
        checked += 1
    assert checked >= 30


def test_tenant_routes_also_require_the_platform_operator_tenant(harness):
    other = harness.add_tenant()
    admin = harness.client.post("/v1/tenants", json={"name": "unit-test-x"}, headers=harness.headers(other, Role.admin))
    assert admin.status_code == 403 and detail_of(admin) == "insufficient_role"


def _planned_run(harness: ApiHarness, tenant_id: str, requested_by: str) -> str:
    """A succeeded plan run requested by ``requested_by`` with an empty policy evaluation (nothing blocks)."""
    ctx = harness.ctx(tenant_id, Role.builder, user_id=requested_by)
    tenant_repo = harness.repo.for_tenant(ctx)
    project = tenant_repo.projects.create("unit-test-project")
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [{"type": "kafka", "mode": "managed"}])
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    tenant_repo.runs.transition(run.id, RunStatus.running)
    tenant_repo.runs.transition(run.id, RunStatus.succeeded)
    get_tenant_state(harness.repo).set_evaluation(tenant_id, run.id, [])
    return run.id


# Feature: dpe-multitenant-platform, Property 5: Role permissions and separation of duties
@PROPERTY_SETTINGS
@given(role=st.sampled_from(list(Role)), separation=st.booleans(), same_user=st.booleans(),
       setting_present=st.booleans())
def test_approval_needs_approve_permission_and_respects_separation_of_duties(
        harness, role, separation, same_user, setting_present):
    settings = {"separation_of_duties": separation} if (separation or setting_present) else {}
    tenant_id = harness.add_tenant(settings)
    approver = harness.user(tenant_id, role)
    requester = approver if same_user else harness.user(tenant_id, Role.builder) + "-requester"
    run_id = _planned_run(harness, tenant_id, requester)

    resp = harness.client.post(f"/v1/deployments/{run_id}/approve", json={}, headers=harness.headers(tenant_id, role))

    if role not in (Role.approver, Role.admin):
        assert resp.status_code == 403 and detail_of(resp) == "insufficient_role"
    elif separation and same_user:
        assert resp.status_code == 403 and detail_of(resp) == "separation_of_duties"
    else:
        assert resp.status_code == 200, resp.text
        assert resp.json()["decision"] == "approved" and resp.json()["run_id"] == run_id
    stored = harness.repo.for_tenant(harness.ctx(tenant_id)).approvals.list(run_id)
    assert len(stored) == (1 if resp.status_code == 200 else 0)
