"""Tenancy: a suspended tenant cannot write through any /v1 route or repository (task 3.5)."""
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
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store import TenantSuspendedError
from dpe_store.models import EnvironmentType, RunAction

# POST /v1/policies/evaluate is read-only but is a POST, so it is blocked too. It is left out of the assertions.
SKIPPED = {("POST", "/v1/policies/evaluate")}

placeholders = st.text(st.characters(whitelist_categories=("Ll", "Nd")), min_size=1, max_size=12)


@pytest.fixture(scope="module", params=BACKENDS)
def harness(request):
    with open_repo(request.param) as repo:
        yield build_app(repo)


def _populate(harness: ApiHarness) -> tuple[str, dict[str, str]]:
    """An active tenant with one of each resource a route can name. Returns the tenant id and path ids."""
    tenant_id = harness.add_tenant()
    tenant_repo = harness.repo.for_tenant(harness.ctx(tenant_id))
    workspace = tenant_repo.workspaces.create("unit-test-workspace")
    project = tenant_repo.projects.create("unit-test-project", workspace_id=workspace.id)
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [{"type": "kafka", "mode": "managed"}])
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan)
    ids = {"workspace_id": workspace.id, "project_id": project.id, "environment_id": env.id,
           "blueprint_id": blueprint.id, "run_id": run.id, "tenant_id": tenant_id}
    return tenant_id, ids


def _snapshot(harness: ApiHarness, tenant_id: str) -> dict:
    repo = harness.repo.for_tenant(harness.ctx(tenant_id))
    return {
        "workspaces": [r.model_dump(mode="json") for r in repo.workspaces.list()],
        "projects": [r.model_dump(mode="json") for r in repo.projects.list()],
        "environments": [r.model_dump(mode="json") for r in repo.environments.list()],
        "runs": [r.model_dump(mode="json") for r in repo.runs.list()],
        "approvals": [r.model_dump(mode="json") for r in repo.approvals.list()],
        "connections": [r.model_dump(mode="json") for r in repo.connections.list()],
        "accounts": [r.model_dump(mode="json") for r in repo.accounts.list()],
        "quotas": [r.model_dump(mode="json") for r in repo.quotas.list()],
        "audit": [e.id for e in repo.audit.list()],
    }


# Feature: dpe-multitenant-platform, Property 3: Suspended tenants cannot write
@PROPERTY_SETTINGS
@given(role=st.sampled_from(list(Role)), placeholder=placeholders)
def test_every_write_route_is_rejected_for_a_suspended_tenant(harness, role, placeholder):
    tenant_id, ids = _populate(harness)
    harness.repo.platform.tenants.set_status(tenant_id, TenantStatus.suspended)
    before = _snapshot(harness, tenant_id)
    headers = harness.headers(tenant_id, role)

    routes = [r for r in v1_routes(harness.app) if (r[0], r[1]) not in SKIPPED]
    writes = [r for r in routes if r[0] != "GET"]
    assert {r[0] for r in writes} >= {"POST", "PUT", "DELETE"}
    for method, path, _, _ in writes:
        resp = send(harness.client, method, fill_path(path, ids, placeholder), headers)
        assert resp.status_code == 403 and resp.json() == {"detail": "tenant_suspended"}, (method, path)
    assert _snapshot(harness, tenant_id) == before

    # Reads still answer: the suspension does not turn into a 401 or a tenant_suspended 403.
    reads = [r for r in routes if r[0] == "GET"]
    assert reads
    for method, path, _, _ in reads:
        resp = send(harness.client, method, fill_path(path, ids, placeholder), headers)
        assert resp.status_code < 500 and resp.status_code != 401 and detail_of(resp) != "tenant_suspended", path
    me = harness.client.get("/v1/me", headers=headers)
    assert me.status_code == 200 and me.json()["tenant_status"] == "suspended"
    assert _snapshot(harness, tenant_id) == before


# Feature: dpe-multitenant-platform, Property 3: Suspended tenants cannot write
@PROPERTY_SETTINGS
@given(role=st.sampled_from(list(Role)), label=placeholders)
def test_repository_writes_of_a_suspended_tenant_raise(harness, role, label):
    tenant_id, ids = _populate(harness)
    harness.repo.platform.tenants.set_status(tenant_id, TenantStatus.suspended)
    before = _snapshot(harness, tenant_id)
    # One context that carries the suspension and one that still says active: the stored status decides too.
    contexts = [
        TenantContext(tenant_id, "unit-test-user", role, TenantStatus.suspended),
        TenantContext(tenant_id, "unit-test-user", role, TenantStatus.active),
    ]
    for ctx in contexts:
        tenant_repo = harness.repo.for_tenant(ctx)
        writes = [
            lambda: tenant_repo.workspaces.create(label),
            lambda: tenant_repo.workspaces.update(ids["workspace_id"], name=label),
            lambda: tenant_repo.workspaces.delete(ids["workspace_id"]),
            lambda: tenant_repo.projects.create(label),
            lambda: tenant_repo.projects.update(ids["project_id"], name=label),
            lambda: tenant_repo.projects.delete(ids["project_id"]),
            lambda: tenant_repo.environments.create(ids["project_id"], label),
            lambda: tenant_repo.environments.update(ids["environment_id"], name=label),
            lambda: tenant_repo.environments.delete(ids["environment_id"]),
            lambda: tenant_repo.blueprints.create_version(ids["project_id"], ids["environment_id"], []),
            lambda: tenant_repo.runs.create(ids["blueprint_id"], RunAction.plan),
        ]
        for write in writes:
            with pytest.raises(TenantSuspendedError):
                write()
    assert _snapshot(harness, tenant_id) == before
    # Reading through the repository is still allowed.
    assert harness.repo.for_tenant(contexts[0]).workspaces.get(ids["workspace_id"]) is not None
