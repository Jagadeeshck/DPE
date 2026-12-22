from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dpe.secrets import SecretResolver
from dpe.tenancy import DEFAULT_TENANT_ID, Role
from dpe_api.app import create_app
from dpe_api.authn import ChainAuthenticator, LegacyEnvAuthenticator, TokenAuthenticator, hash_token
from dpe_api.dependencies import get_authenticator, get_repository, get_runner, get_secret_resolver
from dpe_api.incidents.dependencies import get_clock, get_gateway
from dpe_api.incidents.notify import get_notification_sender
from dpe_store import InMemoryRepository
from incident_helpers import BACKEND, Clock, FakeBackend, FakeGateway, FakeRunner, FakeSender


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
        self.backend = FakeBackend()
        self.runner = FakeRunner()
        self.gateway = FakeGateway()
        self.sender = FakeSender()
        self.clock = Clock()
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: self.repo
        app.dependency_overrides[get_authenticator] = lambda: self.auth
        app.dependency_overrides[get_runner] = lambda: self.runner
        app.dependency_overrides[get_gateway] = lambda: self.gateway
        app.dependency_overrides[get_clock] = lambda: self.clock
        app.dependency_overrides[get_notification_sender] = lambda: self.sender
        resolver = SecretResolver({BACKEND: self.backend})
        app.dependency_overrides[get_secret_resolver] = lambda: resolver
        self.client = TestClient(app)

    def headers(self, tenant: str, role: str = "admin") -> dict[str, str]:
        return {"Authorization": f"Bearer {tenant}-{role}"}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DPE_WORK_ROOT", str(tmp_path))
