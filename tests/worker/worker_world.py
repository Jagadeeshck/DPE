"""Builders and fakes shared by the worker tests. No real secrets, accounts or clouds."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from dpe.secrets import SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_providers import default_registry
from dpe_state import BackendDeps, LockHandle, LockUnavailableError, ModePolicy, build_backend
from dpe_store import InMemoryRepository
from dpe_store.models import (
    ConnectionStatus, RunAction, SecretRef, StateBackendRecord, StateBackendStatus, StateBackendStrategy,
)
from dpe_worker import (
    InMemoryJobQueue, Job, JobCredentials, JobResult, ProcessResult, ProcessSpec, RetryPolicy, Worker,
)

CRED_VALUE = "cred-value-for-tests-1234"
BLUEPRINT = [{"type": "object_storage", "mode": "managed", "settings": {"bucket_name": "orders-data"}}]
START = datetime(2030, 1, 1, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, start: datetime = START) -> None:
        self._now = start
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += timedelta(seconds=seconds)


class FakeStorage:
    """``StorageClient`` fake with a held-lock set and scripted checks."""

    def __init__(self) -> None:
        self.held: set[str] = set()
        self.unreachable = False
        self.lock_calls = 0

    def check_access(self, account, config, resolver) -> bool:
        return True

    def check_lock(self, account, config, resolver) -> bool:
        return True

    def check_encryption(self, account, config, resolver) -> bool:
        return True

    def acquire_lock(self, account, config, key) -> str:
        self.lock_calls += 1
        if self.unreachable:
            raise ConnectionError("backend down")
        if key in self.held:
            raise LockUnavailableError("state is locked")
        self.held.add(key)
        return "lock-token"

    def release_lock(self, account, config, handle: LockHandle) -> None:
        self.held.discard(handle.state_key)


class FakePlatformStore:
    """``PlatformStateStore`` fake."""

    def state_path(self, key: str) -> str:
        return f"/var/lib/dpe/state/{key}/terraform.tfstate"

    def check_access(self, tenant_id) -> bool:
        return True

    check_lock = check_encryption = check_access

    def acquire_lock(self, tenant_id, key) -> str:
        return "platform-lock"

    def release_lock(self, tenant_id, handle: LockHandle) -> None:
        return None


class FakeIssuer:
    """Issues credentials for the account, or for ``account_id`` when set (to model a second account)."""

    def __init__(self, account_id: str | None = None, error: Exception | None = None) -> None:
        self.account_id = account_id
        self.error = error
        self.calls = 0

    def issue(self, tenant_repo, account, resolver, ctx, run_id=None) -> JobCredentials:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return JobCredentials(account_id=self.account_id or account.id, env={"FAKE_CRED": CRED_VALUE})


class FakeExecutor:
    """``ProcessExecutor`` fake. ``script`` maps the Terraform sub-command to (returncode, lines)."""

    def __init__(self, script: dict[str, tuple[int, list[str]]] | None = None) -> None:
        self.script = script or {}
        self.specs: list[ProcessSpec] = []
        self.cancel_after: str | None = None

    def run(self, spec: ProcessSpec, on_line: Callable[[str], None], cancel_check: Callable[[], bool]):
        self.specs.append(spec)
        step = spec.argv[1]
        if self.cancel_after == step:
            return ProcessResult(returncode=-15, cancelled=True)
        code, lines = self.script.get(step, (0, [f"{step} ok"]))
        for line in lines:
            on_line(line)
        return ProcessResult(returncode=code)


class ScriptedRunner:
    """``JobRunner`` fake returning the scripted results in order, then the last one forever."""

    def __init__(self, results: list[JobResult]) -> None:
        self.results = results
        self.calls = 0

    def run(self, job: Job, ctx: TenantContext, secrets) -> JobResult:
        result = self.results[min(self.calls, len(self.results) - 1)]
        self.calls += 1
        return result


@dataclass
class World:
    repo: Any
    ctx: TenantContext
    t: Any
    project_id: str
    environment_id: str
    account: Any
    backend: StateBackendRecord | None
    blueprint: Any
    storage: FakeStorage = field(default_factory=FakeStorage)
    platform: FakePlatformStore = field(default_factory=FakePlatformStore)

    def new_run(self, action: RunAction = RunAction.plan):
        return self.t.runs.create(self.blueprint.id, action)

    def backend_factory(self, policy: ModePolicy | None = None):
        deps = BackendDeps(registry=default_registry(), policy=policy or ModePolicy(), storage=self.storage,
                           platform=self.platform)
        return lambda record, account: build_backend(record, account, deps)


def make_world(repo: Any = None, *, backend: str | None = "active", account_active: bool = True,
               suspended: bool = False, role: Role = Role.admin, poc: bool = False,
               strategy: StateBackendStrategy = StateBackendStrategy.tenant_account) -> World:
    """A tenant with project, environment, bound account, optional state backend and one blueprint version.

    ``backend`` is None (none), "pending", "failed" or "active".
    """
    repo = repo if repo is not None else InMemoryRepository()
    tenant = repo.platform.tenants.create(f"t-{uuid.uuid4().hex[:8]}", {"poc": True} if poc else None)
    ctx = TenantContext(tenant_id=tenant.id, user_id="user-1", role=role, tenant_status=TenantStatus.active)
    t = repo.for_tenant(ctx)
    project = t.projects.create("orders")
    connection = t.connections.create("aws", "main", SecretRef(backend="aws-secretsmanager", name="tenant-role",
                                                               scope=ctx.tenant_id))
    account = t.accounts.create("aws", "111111111111", connection.id)
    if account_active:
        account = t.accounts.set_status(account.id, ConnectionStatus.active)
    environment = t.environments.create(project.id, "dev", region="eu-west-1", account_id=account.id)
    record = None
    if backend is not None:
        config = {"bucket": "tenant-state", "lock_table": "tenant-locks"} \
            if strategy == StateBackendStrategy.tenant_account else {}
        record = t.state_backends.create(environment.id, strategy, config)
        if backend != "pending":
            record = t.state_backends.set_status(record.id, StateBackendStatus(backend), START)
    blueprint = t.blueprints.create_version(project.id, environment.id, BLUEPRINT)
    if suspended:
        repo.platform.tenants.set_status(tenant.id, TenantStatus.suspended)
    return World(repo, ctx, t, project.id, environment.id, account, record, blueprint)


def make_worker(world: World, runner, queue=None, clock: FakeClock | None = None, **kwargs) -> tuple[Worker, Any]:
    clock = clock or FakeClock()
    queue = queue or InMemoryJobQueue(world.repo, clock.now)
    kwargs.setdefault("heartbeat_interval", 3600.0)
    kwargs.setdefault("retry_policy", RetryPolicy(max_attempts=2, base_delay=1.0))
    worker = Worker(queue, world.repo, runner, clock=clock.now, sleep=lambda _s: None, **kwargs)
    return worker, queue


class JsonBackend:
    """Secret backend returning one JSON document, for ``JsonEnvCredentialIssuer`` tests."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def fetch(self, name: str) -> str:
        return self.payload if isinstance(self.payload, str) else json.dumps(self.payload)


def json_resolver(payload: Any) -> SecretResolver:
    return SecretResolver({"aws-secretsmanager": JsonBackend(payload)})
