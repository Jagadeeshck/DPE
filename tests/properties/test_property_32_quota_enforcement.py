"""Quota enforcement (task 13.2)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import BACKENDS, PROPERTY_SETTINGS, build_app, new_ctx, open_repo
from dpe.tenancy import Role
from dpe_store import QuotaExceededError
from dpe_store.models import RunAction, RunStatus

QUOTAS = ["projects", "environments"]
limits = st.integers(min_value=0, max_value=6)
extra = st.integers(min_value=0, max_value=4)


def _create(tenant_repo, quota: str, index: int, project_id: str | None):
    if quota == "projects":
        return tenant_repo.projects.create(f"unit-test-p{index}", enforce_quota=True)
    return tenant_repo.environments.create(project_id, f"unit-test-e{index}", enforce_quota=True)


def _count(tenant_repo, quota: str) -> int:
    return tenant_repo.projects.count() if quota == "projects" else len(tenant_repo.environments.list())


# Feature: dpe-multitenant-platform, Property 32: Quota enforcement
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(quota=st.sampled_from(QUOTAS), limit=limits, beyond=extra, other_limit=limits, other_creates=extra)
def test_creates_beyond_the_limit_are_rejected_naming_the_quota(kind, quota, limit, beyond, other_limit, other_creates):
    with open_repo(kind) as repo:
        ctx_a, ctx_b = new_ctx(repo), new_ctx(repo)
        a, b = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
        project_a = a.projects.create("unit-test-parent").id
        project_b = b.projects.create("unit-test-parent").id
        # The parent project counts against "projects", so measure from the current count.
        base_a = _count(a, quota)
        a.quotas.set(quota, base_a + limit)
        accepted = rejected = 0
        for index in range(limit + beyond):
            try:
                _create(a, quota, index, project_a)
                accepted += 1
            except QuotaExceededError as exc:
                rejected += 1
                assert exc.name == quota and exc.limit == base_a + limit
                assert quota in str(exc)
        assert (accepted, rejected) == (limit, beyond)
        assert _count(a, quota) == base_a + limit
        # Tenant B has its own counts and its own limit, and sees nothing of A.
        base_b = _count(b, quota)
        assert base_b == 1 if quota == "projects" else base_b == 0
        assert b.quotas.list() == [] and b.usage.list() == []
        for index in range(other_creates):  # B has no quota: nothing is refused
            _create(b, quota, index, project_b)
        assert _count(b, quota) == base_b + other_creates
        b.quotas.set(quota, base_b + other_creates + other_limit)
        for index in range(other_limit):
            _create(b, quota, 100 + index, project_b)
        with pytest.raises(QuotaExceededError) as exc:
            _create(b, quota, 999, project_b)
        assert exc.value.limit == base_b + other_creates + other_limit
        assert _count(a, quota) == base_a + limit  # B's creates did not move A's count
        assert [q.name for q in b.quotas.list()] == [quota]
        assert [(q.name, q.limit) for q in a.quotas.list()] == [(quota, base_a + limit)]


# Feature: dpe-multitenant-platform, Property 32: Quota enforcement
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(limit=st.integers(min_value=1, max_value=4), ops=st.lists(st.booleans(), min_size=1, max_size=14))
def test_concurrent_runs_quota_frees_capacity_when_runs_finish(kind, limit, ops):
    with open_repo(kind) as repo:
        ctx = new_ctx(repo)
        tenant_repo = repo.for_tenant(ctx)
        project = tenant_repo.projects.create("unit-test-project")
        env = tenant_repo.environments.create(project.id, "unit-test-env")
        blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [{"type": "kafka", "mode": "managed"}])
        tenant_repo.quotas.set("concurrent_runs", limit)
        active: list[str] = []
        for start in ops:
            if start:
                if len(active) < limit:
                    run = tenant_repo.runs.create(blueprint.id, RunAction.plan, enforce_quota=True)
                    active.append(run.id)
                else:
                    with pytest.raises(QuotaExceededError) as exc:
                        tenant_repo.runs.create(blueprint.id, RunAction.plan, enforce_quota=True)
                    assert exc.value.name == "concurrent_runs" and exc.value.limit == limit
            elif active:
                finished = active.pop(0)
                tenant_repo.runs.transition(finished, RunStatus.running)
                tenant_repo.runs.transition(finished, RunStatus.succeeded)
            queued_or_running = tenant_repo.runs.list(status=RunStatus.queued) + tenant_repo.runs.list(
                status=RunStatus.running)
            assert len(queued_or_running) == len(active) <= limit


# HTTP ------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module", params=BACKENDS)
def harness(request):
    with open_repo(request.param) as repo:
        yield build_app(repo)


# Feature: dpe-multitenant-platform, Property 32: Quota enforcement
@PROPERTY_SETTINGS
@given(quota=st.sampled_from(QUOTAS), limit=limits, beyond=extra, other_creates=extra)
def test_the_api_answers_429_naming_the_quota_and_other_tenants_are_unaffected(
        harness, quota, limit, beyond, other_creates):
    client = harness.client
    tenant_a, tenant_b = harness.add_tenant(), harness.add_tenant()
    head_a, head_b = harness.headers(tenant_a, Role.admin), harness.headers(tenant_b, Role.admin)
    project_a = client.post("/v1/projects", json={"name": "unit-test-parent"}, headers=head_a).json()["id"]
    project_b = client.post("/v1/projects", json={"name": "unit-test-parent"}, headers=head_b).json()["id"]
    base = 1 if quota == "projects" else 0
    put = client.put("/v1/quotas", json={"name": quota, "limit": base + limit}, headers=head_a)
    assert put.status_code == 200, put.text

    def post(headers, index, project_id):
        if quota == "projects":
            return client.post("/v1/projects", json={"name": f"unit-test-{index}"}, headers=headers)
        return client.post("/v1/environments", json={"name": f"unit-test-{index}", "project_id": project_id},
                           headers=headers)

    statuses = [post(head_a, i, project_a) for i in range(limit + beyond)]
    assert [r.status_code for r in statuses] == [201] * limit + [429] * beyond
    for refused in statuses[limit:]:
        detail = refused.json()["detail"]
        assert detail["code"] == "quota_exceeded" and detail["quota"] == quota and detail["limit"] == base + limit
    for index in range(other_creates):
        assert post(head_b, index, project_b).status_code == 201
    usage_a = client.get("/v1/usage", headers=head_a).json()
    usage_b = client.get("/v1/usage", headers=head_b).json()
    assert usage_a["quotas"] == [{"name": quota, "limit": base + limit, "used": base + limit}]
    assert usage_b["quotas"] == [] and usage_b["records"] == []
    assert tenant_a not in str(usage_b) and tenant_b not in str(usage_a)
    # Another tenant's quota is never visible or settable from a body.
    mismatch = client.put("/v1/quotas", json={"name": quota, "limit": 0, "tenant_id": tenant_a}, headers=head_b)
    assert mismatch.status_code == 403
    assert client.get("/v1/usage", headers=head_a).json()["quotas"][0]["limit"] == base + limit
