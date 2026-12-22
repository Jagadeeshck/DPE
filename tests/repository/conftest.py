from __future__ import annotations

import pytest

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store import InMemoryRepository


@pytest.fixture
def repo():
    return InMemoryRepository()


def make_ctx(repo, name: str, role: Role = Role.admin) -> TenantContext:
    tenant = repo.platform.tenants.create(name)
    return TenantContext(tenant_id=tenant.id, user_id=f"user-{name}", role=role, tenant_status=TenantStatus.active)


@pytest.fixture
def ctx_a(repo):
    return make_ctx(repo, "a")


@pytest.fixture
def ctx_b(repo):
    return make_ctx(repo, "b")


@pytest.fixture
def env_a(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("orders")
    return t.environments.create(project.id, "dev")
