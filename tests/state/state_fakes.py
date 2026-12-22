"""Secret-free fakes for the state backend clients and a small in-memory tenant setup."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_providers.contract import RenderContext
from dpe_state import LockHandle, LockUnavailableError
from dpe_store import InMemoryRepository
from dpe_store.models import SecretRef, StateBackendRecord, StateBackendStrategy, TenantAccount


@dataclass
class FakeChecks:
    """Scripted results. A value that is an Exception instance is raised instead of returned."""
    access: object = True
    lock: object = True
    encryption: object = True

    def _result(self, value: object) -> bool:
        if isinstance(value, Exception):
            raise value
        return bool(value)


@dataclass
class FakeStorageClient(FakeChecks):
    held: set = field(default_factory=set)
    calls: list = field(default_factory=list)
    acquire_error: Exception | None = None

    def check_access(self, account, config, resolver) -> bool:
        self.calls.append("access")
        return self._result(self.access)

    def check_lock(self, account, config, resolver) -> bool:
        self.calls.append("lock")
        return self._result(self.lock)

    def check_encryption(self, account, config, resolver) -> bool:
        self.calls.append("encryption")
        return self._result(self.encryption)

    def acquire_lock(self, account, config, key) -> str:
        if self.acquire_error is not None:
            raise self.acquire_error
        if key in self.held:
            raise LockUnavailableError("state is locked")
        self.held.add(key)
        return f"lock-{len(self.held)}"

    def release_lock(self, account, config, handle: LockHandle) -> None:
        self.held.discard(handle.state_key)


@dataclass
class FakeTfcClient(FakeChecks):
    held: set = field(default_factory=set)

    def check_workspace_access(self, config) -> bool:
        return self._result(self.access)

    def supports_locking(self, config) -> bool:
        return self._result(self.lock)

    def workspace_encrypts_state(self, config) -> bool:
        return self._result(self.encryption)

    def lock_workspace(self, config, key) -> str:
        if key in self.held:
            raise LockUnavailableError("workspace is locked")
        self.held.add(key)
        return "tfc-lock"

    def unlock_workspace(self, config, handle: LockHandle) -> None:
        self.held.discard(handle.state_key)


@dataclass
class FakePlatformStore(FakeChecks):
    held: set = field(default_factory=set)
    calls: list = field(default_factory=list)

    def state_path(self, key: str) -> str:
        return f"/var/lib/dpe/state/{key}/terraform.tfstate"

    def check_access(self, tenant_id) -> bool:
        self.calls.append("access")
        return self._result(self.access)

    def check_lock(self, tenant_id) -> bool:
        return self._result(self.lock)

    def check_encryption(self, tenant_id) -> bool:
        return self._result(self.encryption)

    def acquire_lock(self, tenant_id, key) -> str:
        if key in self.held:
            raise LockUnavailableError("state is locked")
        self.held.add(key)
        return "platform-lock"

    def release_lock(self, tenant_id, handle: LockHandle) -> None:
        self.held.discard(handle.state_key)


@dataclass
class Setup:
    repo: InMemoryRepository
    ctx: TenantContext
    t: object  # tenant repository
    project_id: str
    environment_id: str
    account: TenantAccount

    def backend(self, strategy: StateBackendStrategy, config: dict | None = None) -> StateBackendRecord:
        return self.t.state_backends.create(self.environment_id, strategy, config)

    def render_ctx(self, run_id: str | None = None, region: str | None = "eu-west-1") -> RenderContext:
        return RenderContext(self.ctx.tenant_id, self.project_id, self.environment_id, region=region, run_id=run_id)


def make_setup(provider_id: str = "aws", external_id: str = "111111111111", poc: bool = False) -> Setup:
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create(f"t-{uuid.uuid4().hex[:8]}", {"poc": True} if poc else None)
    ctx = TenantContext(tenant_id=tenant.id, user_id="user-1", role=Role.admin, tenant_status=TenantStatus.active)
    t = repo.for_tenant(ctx)
    project = t.projects.create("orders")
    conn = t.connections.create(provider_id, "main", SecretRef(backend="aws-secretsmanager", name="role",
                                                               scope=ctx.tenant_id))
    account = t.accounts.create(provider_id, external_id, conn.id)
    env = t.environments.create(project.id, "dev", account_id=account.id)
    return Setup(repo, ctx, t, project.id, env.id, account)
