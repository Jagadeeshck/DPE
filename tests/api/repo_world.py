"""A two-tenant API world over a given repository (memory or PostgreSQL) for tests that run on both.

``tests/api/conftest.py`` builds its ``World`` on ``InMemoryRepository`` only. Modules that must also run against
``PostgresRepository`` import the ``world`` fixture from here. The PostgreSQL variant is skipped when
``DPE_TEST_DATABASE_URL`` is not set, and gives each test its own tenants (a shared database keeps old ones).
"""
from __future__ import annotations

import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dpe.tenancy import DEFAULT_TENANT_ID, Role
from dpe_api.app import create_app
from dpe_api.authn import ChainAuthenticator, LegacyEnvAuthenticator, TokenAuthenticator, hash_token
from dpe_api.dependencies import get_authenticator, get_repository
from dpe_store import InMemoryRepository


class RepoWorld:
    def __init__(self, repo: Any) -> None:
        self.repo = repo
        if repo.platform.tenants.get(DEFAULT_TENANT_ID) is None:
            repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
        self.tokens = TokenAuthenticator(repo)
        self.tenant_ids: dict[str, str] = {"default": DEFAULT_TENANT_ID}
        for name in ("a", "b"):
            self.add_tenant(name)
        self.auth = ChainAuthenticator([self.tokens, LegacyEnvAuthenticator(repo)])
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: repo
        app.dependency_overrides[get_authenticator] = lambda: self.auth
        self.client = TestClient(app)

    def add_tenant(self, name: str, settings: dict[str, Any] | None = None) -> str:
        tenant_id = self.repo.platform.tenants.create(name, settings).id
        self.tenant_ids[name] = tenant_id
        for role in Role:
            user = f"{name}-{role.value}"
            self.tokens.add_hashed_token(hash_token(user), tenant_id, user, role)
        return tenant_id

    def headers(self, tenant: str, role: str = "admin") -> dict[str, str]:
        return {"Authorization": f"Bearer {tenant}-{role}"}


@pytest.fixture(params=["memory", "postgres"])
def world(request):
    if request.param == "memory":
        yield RepoWorld(InMemoryRepository())
        return
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("DPE_TEST_DATABASE_URL is not set")
    from dpe_store.migrate import upgrade
    from dpe_store.postgres import PostgresRepository
    upgrade(url)
    repository = PostgresRepository(url)
    yield RepoWorld(repository)
    repository.dispose()
