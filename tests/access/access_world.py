from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from access_fakes import (
    BACKEND,
    Clock,
    FakeSender,
    PermissionTrackingClient,
    SecretBackendFake,
    WritePolicy,
    integration_config,
    make_provider,
    sales_scope,
)
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import DEFAULT_TENANT_ID, Role
from dpe_api.access.dependencies import (
    get_connector_provider,
    get_external_write_policy,
    get_plugin_trusted_keys,
)
from dpe_api.access.service import AccessService
from dpe_api.app import create_app
from dpe_api.authn import ChainAuthenticator, LegacyEnvAuthenticator, TokenAuthenticator, hash_token
from dpe_api.dependencies import get_authenticator, get_repository, get_secret_resolver
from dpe_api.incidents.dependencies import get_clock
from dpe_api.incidents.notify import NotificationService, get_notification_sender
from dpe_store import InMemoryRepository
from dpe_worker.scheduled import ScheduledTasks

EXTRA_USERS = {"approver2": Role.approver, "owner": Role.viewer}


class World:
    """Two tenants plus the default tenant with a token per role, extra users ``approver2`` and ``owner``, a fake
    platform and fake secret backend. Tokens are test-only values."""

    def __init__(self, flavor: str | None = None) -> None:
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
            for extra, role in EXTRA_USERS.items():
                user = f"{name}-{extra}"
                self.tokens.add_hashed_token(hash_token(user), tenant_id, user, role)
        self.auth = ChainAuthenticator([self.tokens, LegacyEnvAuthenticator(self.repo)])
        self.backend = SecretBackendFake()
        self.platform = PermissionTrackingClient()
        self.provider, self.hostile = make_provider(self.platform, flavor)
        self.sender = FakeSender()
        self.clock = Clock()
        self.write_policy = WritePolicy()
        self.trusted_keys: dict[str, bytes] = {}
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: self.repo
        app.dependency_overrides[get_authenticator] = lambda: self.auth
        app.dependency_overrides[get_secret_resolver] = lambda: SecretResolver({BACKEND: self.backend})
        app.dependency_overrides[get_notification_sender] = lambda: self.sender
        app.dependency_overrides[get_clock] = lambda: self.clock
        app.dependency_overrides[get_connector_provider] = lambda: self.provider
        app.dependency_overrides[get_external_write_policy] = lambda: self.write_policy
        app.dependency_overrides[get_plugin_trusted_keys] = lambda: self.trusted_keys
        self.client = TestClient(app)

    def headers(self, tenant: str, role: str = "admin") -> dict[str, str]:
        return {"Authorization": f"Bearer {tenant}-{role}"}

    # -- setup helpers -----------------------------------------------------------------------------------------------
    def secret_ref(self, tenant: str, leaf: str = "snowflake-admin") -> dict[str, str]:
        tenant_id = self.tenant_ids[tenant]
        return {"backend": BACKEND, "name": f"dpe/tenants/{tenant_id}/{leaf}", "scope": tenant_id}

    def configure(self, tenant: str = "a", production: bool = False, data_owner: str | None = None,
                  with_secret: bool = True) -> str | None:
        """Save the connector integration through the API. Returns the generated admin secret value."""
        ref = self.secret_ref(tenant)
        value = self.backend.add(ref["name"]) if with_secret else None
        config = integration_config(production, data_owner)
        resp = self.client.put("/v1/integrations/connectors/snowflake", headers=self.headers(tenant),
                               json={"admin_ref": ref, "config": config})
        assert resp.status_code == 200, resp.text
        return value

    def add_channel(self, tenant: str = "a") -> str:
        ref = self.secret_ref(tenant, "notify")
        self.backend.add(ref["name"])
        resp = self.client.post("/v1/notification-channels", headers=self.headers(tenant), json={
            "kind": "webhook", "name": "ops", "secret_ref": ref, "events": []})
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    def submit(self, tenant: str = "a", role: str = "builder", mode: str = "read", scope: dict[str, Any] | None = None,
               duration: str = "P7D", **extra: Any):
        body = {"platform_id": "snowflake", "access_mode": mode, "scope": sales_scope() if scope is None else scope,
                "justification": "quarterly reporting", "duration": duration, **extra}
        return self.client.post("/v1/access-requests", headers=self.headers(tenant, role), json=body)

    def worker_tasks(self) -> ScheduledTasks:
        """The worker side: the only place that gets the connector provider and the secret resolver."""
        resolver = SecretResolver({BACKEND: self.backend})
        service = AccessService(self.repo, self.provider, resolver, Redactor(), self.write_policy,
                                NotificationService(self.repo, resolver, Redactor(), self.sender), self.clock)
        return ScheduledTasks(self.repo, service, clock=self.clock)

    def tick(self):
        return self.worker_tasks().tick()

    def post_approve(self, request_id: str, tenant: str = "a", role: str = "approver"):
        """Approve through the API only. Nothing is granted until the worker ticks."""
        return self.client.post(f"/v1/access-requests/{request_id}/approve", headers=self.headers(tenant, role))

    def approve(self, request_id: str, tenant: str = "a", role: str = "approver"):
        """Approve through the API, then let the worker run its tick, like a running deployment would."""
        response = self.post_approve(request_id, tenant, role)
        self.tick()
        return response

    def get_request(self, request_id: str, tenant: str = "a", role: str = "admin") -> dict[str, Any]:
        resp = self.client.get(f"/v1/access-requests/{request_id}", headers=self.headers(tenant, role))
        assert resp.status_code == 200, resp.text
        return resp.json()

    def active_grant(self, tenant: str = "a", **kwargs: Any) -> tuple[str, str]:
        """Submit by a builder and approve by an approver. Returns (request_id, grant_id) of the active grant."""
        resp = self.submit(tenant, **kwargs)
        assert resp.status_code == 201, resp.text
        request_id = resp.json()["id"]
        assert self.approve(request_id, tenant).status_code == 200
        request = self.get_request(request_id, tenant)
        assert request["state"] == "active", request
        return request_id, request["grant_id"]
