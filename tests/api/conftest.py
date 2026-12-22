from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dpe.tenancy import DEFAULT_TENANT_ID, Role
from dpe_api.app import create_app
from dpe_api.authn import (
    ChainAuthenticator,
    LegacyEnvAuthenticator,
    TokenAuthenticator,
    hash_token,
)
from dpe_api.dependencies import get_authenticator, get_repository
from dpe_store import InMemoryRepository


class World:
    """Two tenants plus the default tenant, each with tokens per role. Tokens here are test-only values."""

    def __init__(self) -> None:
        self.repo = InMemoryRepository()
        self.repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
        self.tokens = TokenAuthenticator(self.repo)
        self.tenant_ids: dict[str, str] = {"default": DEFAULT_TENANT_ID}
        for name in ("a", "b"):
            self.tenant_ids[name] = self.repo.platform.tenants.create(name).id
        for name, tenant_id in self.tenant_ids.items():
            for role in Role:
                user = f"{name}-{role.value}"
                self.tokens.add_hashed_token(hash_token(user), tenant_id, user, role)
        self.auth = ChainAuthenticator([self.tokens, LegacyEnvAuthenticator(self.repo)])
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: self.repo
        app.dependency_overrides[get_authenticator] = lambda: self.auth
        self.client = TestClient(app)

    def headers(self, tenant: str, role: str = "admin") -> dict[str, str]:
        return {"Authorization": f"Bearer {tenant}-{role}"}


@pytest.fixture
def world() -> World:
    return World()
