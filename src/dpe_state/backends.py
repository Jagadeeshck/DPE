"""The three state backend strategies behind the contract ``StateBackend`` Protocol.

Clients are injected Protocols so tests use fakes and the worker plugs in cloud SDK implementations. A client
method returns ``True`` when the check passes. It may return ``False`` or raise: ``verify`` turns both into a failed
``CheckResult`` (exception text is redacted). Lock methods raise ``LockUnavailableError`` on contention.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

from dpe.secrets import Redactor, SecretResolver
from dpe_providers.contract import RenderContext
from dpe_providers.registry import ProviderRegistry
from dpe_state.activation import ModePolicy
from dpe_state.keys import state_key
from dpe_state.models import (
    BackendCheck, BackendUnreachableError, CheckResult, LockHandle, StateBackendError,
)
from dpe_store.models import StateBackendRecord, StateBackendStrategy, TenantAccount


class StateBackend(Protocol):
    strategy: str

    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck: ...

    def init_config(self, ctx: RenderContext) -> dict: ...

    def acquire_lock(self, ctx: RenderContext) -> LockHandle: ...


class StorageClient(Protocol):
    """Access to the tenant's own bucket and lock mechanism, using the tenant connection's credentials."""

    def check_access(self, account: TenantAccount, config: Mapping[str, str], resolver: SecretResolver) -> bool: ...

    def check_lock(self, account: TenantAccount, config: Mapping[str, str], resolver: SecretResolver) -> bool: ...

    def check_encryption(self, account: TenantAccount, config: Mapping[str, str],
                         resolver: SecretResolver) -> bool: ...

    def acquire_lock(self, account: TenantAccount, config: Mapping[str, str], key: str) -> str: ...

    def release_lock(self, account: TenantAccount, config: Mapping[str, str], handle: LockHandle) -> None: ...


class TfcClient(Protocol):
    def check_workspace_access(self, config: Mapping[str, str]) -> bool: ...

    def supports_locking(self, config: Mapping[str, str]) -> bool: ...

    def workspace_encrypts_state(self, config: Mapping[str, str]) -> bool: ...

    def lock_workspace(self, config: Mapping[str, str], key: str) -> str: ...

    def unlock_workspace(self, config: Mapping[str, str], handle: LockHandle) -> None: ...


class PlatformStateStore(Protocol):
    def state_path(self, key: str) -> str: ...

    def check_access(self, tenant_id: str) -> bool: ...

    def check_lock(self, tenant_id: str) -> bool: ...

    def check_encryption(self, tenant_id: str) -> bool: ...

    def acquire_lock(self, tenant_id: str, key: str) -> str: ...

    def release_lock(self, tenant_id: str, handle: LockHandle) -> None: ...


def _run_check(fn: Callable[[], bool], ok_message: str, fail_message: str) -> CheckResult:
    try:
        ok = fn() is True
    except Exception as exc:  # a failed check, never an exception; the text is scrubbed before it is kept
        text = Redactor().scrub_text(f"{type(exc).__name__}: {exc}")
        return CheckResult(False, f"{fail_message} ({text})")
    return CheckResult(ok, ok_message if ok else fail_message)


def _acquire(fn: Callable[[], str], key: str) -> LockHandle:
    try:
        token = fn()
    except StateBackendError:
        raise
    except Exception as exc:
        text = Redactor().scrub_text(f"{type(exc).__name__}: {exc}")
        raise BackendUnreachableError(f"state backend could not be reached ({text})") from None
    return LockHandle(key, token)


def _release(fn: Callable[[], None]) -> None:
    try:
        fn()
    except StateBackendError:
        raise
    except Exception as exc:
        text = Redactor().scrub_text(f"{type(exc).__name__}: {exc}")
        raise BackendUnreachableError(f"state backend could not be reached ({text})") from None


def _key_for(record: StateBackendRecord, ctx: RenderContext) -> str:
    """State key for ``ctx``. The context must belong to the record's tenant and environment."""
    if ctx.tenant_id != record.tenant_id or ctx.environment_id != record.environment_id:
        raise StateBackendError("render context does not match the state backend's tenant and environment")
    return state_key(ctx.tenant_id, ctx.project_id, ctx.environment_id)


def _failed(message: str) -> CheckResult:
    return CheckResult(False, message)


class TenantAccountBackend:
    """State and lock in the tenant's own account. The backend block comes from the provider adapter."""
    strategy = StateBackendStrategy.tenant_account.value

    def __init__(self, record: StateBackendRecord, account: TenantAccount, client: StorageClient,
                 registry: ProviderRegistry) -> None:
        self._record = record
        self._account = account
        self._client = client
        self._registry = registry

    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck:
        if account.id != self._record.account_id or account.tenant_id != self._record.tenant_id:
            mismatch = _failed("account is not the account bound to this state backend")
            return BackendCheck(mismatch, mismatch, mismatch)
        cfg, c = self._record.config, self._client
        return BackendCheck(
            _run_check(lambda: c.check_access(account, cfg, resolver), "state bucket is reachable",
                       "state bucket is not reachable with the tenant role"),
            _run_check(lambda: c.check_lock(account, cfg, resolver), "state lock works", "state lock does not work"),
            _run_check(lambda: c.check_encryption(account, cfg, resolver), "state is encrypted",
                       "state encryption is not enforced"),
        )

    def init_config(self, ctx: RenderContext) -> dict:
        _key_for(self._record, ctx)
        cfg = self._record.config
        placed = dataclasses.replace(ctx, state_bucket=cfg.get("bucket"), state_lock_table=cfg.get("lock_table"),
                                     region=ctx.region or cfg.get("region"))
        return self._registry.get(self._account.provider_id).backend_config(placed)

    def acquire_lock(self, ctx: RenderContext) -> LockHandle:
        key = _key_for(self._record, ctx)
        return _acquire(lambda: self._client.acquire_lock(self._account, self._record.config, key), key)

    def release_lock(self, handle: LockHandle) -> None:
        _release(lambda: self._client.release_lock(self._account, self._record.config, handle))


class TfcWorkspaceBackend:
    """The tenant's own HCP Terraform or Terraform Enterprise workspace."""
    strategy = StateBackendStrategy.tfc_workspace.value

    def __init__(self, record: StateBackendRecord, client: TfcClient) -> None:
        self._record = record
        self._client = client

    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck:
        cfg, c = self._record.config, self._client
        return BackendCheck(
            _run_check(lambda: c.check_workspace_access(cfg), "workspace is reachable",
                       "workspace is not reachable with the tenant token"),
            _run_check(lambda: c.supports_locking(cfg), "workspace locking works", "workspace locking does not work"),
            _run_check(lambda: c.workspace_encrypts_state(cfg), "workspace state is encrypted",
                       "workspace state encryption is not confirmed"),
        )

    def init_config(self, ctx: RenderContext) -> dict:
        _key_for(self._record, ctx)
        cfg = self._record.config
        block: dict[str, Any] = {"backend": "remote", "organization": cfg["organization"],
                                 "workspace": cfg["workspace"]}
        if cfg.get("hostname"):
            block["hostname"] = cfg["hostname"]
        return block

    def acquire_lock(self, ctx: RenderContext) -> LockHandle:
        key = _key_for(self._record, ctx)
        return _acquire(lambda: self._client.lock_workspace(self._record.config, key), key)

    def release_lock(self, handle: LockHandle) -> None:
        _release(lambda: self._client.unlock_workspace(self._record.config, handle))


class PlatformManagedBackend:
    """State held by DPE, encrypted per tenant. Development mode and proof-of-concept tenants only."""
    strategy = StateBackendStrategy.platform_managed.value

    def __init__(self, record: StateBackendRecord, store: PlatformStateStore, policy: ModePolicy) -> None:
        policy.require(record.strategy, record.tenant_id)
        self._record = record
        self._store = store
        self._policy = policy

    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck:
        self._policy.require(self._record.strategy, self._record.tenant_id)
        tenant, s = self._record.tenant_id, self._store
        return BackendCheck(
            _run_check(lambda: s.check_access(tenant), "platform state store is reachable",
                       "platform state store is not reachable"),
            _run_check(lambda: s.check_lock(tenant), "state lock works", "state lock does not work"),
            _run_check(lambda: s.check_encryption(tenant), "state is encrypted", "state encryption is not enforced"),
        )

    def init_config(self, ctx: RenderContext) -> dict:
        self._policy.require(self._record.strategy, self._record.tenant_id)
        return {"backend": "local", "path": self._store.state_path(_key_for(self._record, ctx))}

    def acquire_lock(self, ctx: RenderContext) -> LockHandle:
        self._policy.require(self._record.strategy, self._record.tenant_id)
        key = _key_for(self._record, ctx)
        return _acquire(lambda: self._store.acquire_lock(self._record.tenant_id, key), key)

    def release_lock(self, handle: LockHandle) -> None:
        _release(lambda: self._store.release_lock(self._record.tenant_id, handle))


@dataclass(frozen=True)
class BackendDeps:
    """Everything ``build_backend`` may need. Set only the clients for the strategies in use."""
    registry: ProviderRegistry
    policy: ModePolicy
    storage: StorageClient | None = None
    tfc: TfcClient | None = None
    platform: PlatformStateStore | None = None


def build_backend(record: StateBackendRecord, account: TenantAccount, deps: BackendDeps) -> StateBackend:
    """Return the strategy implementation for ``record``."""
    strategy = StateBackendStrategy(record.strategy)
    if strategy == StateBackendStrategy.tenant_account and deps.storage is not None:
        return TenantAccountBackend(record, account, deps.storage, deps.registry)
    if strategy == StateBackendStrategy.tfc_workspace and deps.tfc is not None:
        return TfcWorkspaceBackend(record, deps.tfc)
    if strategy == StateBackendStrategy.platform_managed and deps.platform is not None:
        return PlatformManagedBackend(record, deps.platform, deps.policy)
    raise StateBackendError(f"no client is configured for state backend strategy '{strategy.value}'")
