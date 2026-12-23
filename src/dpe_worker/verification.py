"""Worker-side verification of connections, accounts and state backends.

The API process never calls a cloud or resolves a cloud secret. In queue mode its verify routes only set a record to
``pending``. ``VerificationTasks`` runs in the worker (the ``scheduled=`` slot of ``Worker``) and settles every
``pending`` record of every non-suspended tenant, in dependency order: connection, then account, then state backend.

A record is settled as ``failed`` when its prerequisite failed. It stays ``pending`` while the prerequisite is still
pending. Only the exception type name is logged, never exception text, a secret value or a cloud identifier.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus
from dpe_providers.contract import ConnectionRef
from dpe_providers.registry import ProviderRegistry
from dpe_state import ModePolicy, StateBackend, StateBackendError, activate_backend
from dpe_store.models import (
    Connection, ConnectionStatus, StateBackendRecord, StateBackendStatus, TenantAccount,
)
from dpe_worker.queue import Clock, utcnow

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = timedelta(seconds=10)
VERIFIER_USER = "dpe-verifier"
ASSUME_ROLE = "aws_assume_role"


@dataclass
class TenantVerification:
    connections: int = 0
    accounts: int = 0
    backends: int = 0
    error: str | None = None


@dataclass
class VerificationResult:
    tenants: dict[str, TenantVerification] = field(default_factory=dict)


class _ContractResolver:
    """Adapts ``SecretResolver`` to the provider contract (returns the value as text) and registers every resolved
    value in a redactor that lives for one check only."""

    def __init__(self, resolver: SecretResolver, redactor: Redactor) -> None:
        self._resolver = resolver
        self._redactor = redactor

    def resolve(self, ref: Any, tenant_id: str) -> str:
        value = self._resolver.resolve(ref, tenant_id)
        self._redactor.register(value)
        return value.reveal()


class VerificationTasks:
    def __init__(self, repository: Any, registry: ProviderRegistry, resolver: SecretResolver, issuer: Any,
                 backend_factory: Callable[[StateBackendRecord, TenantAccount], StateBackend],
                 mode_policy: ModePolicy, clock: Clock = utcnow, interval: timedelta = DEFAULT_INTERVAL,
                 redactor: Redactor | None = None,
                 probed_providers: frozenset[str] = frozenset({"aws"})) -> None:
        self.repository = repository
        self.registry = registry
        self.resolver = resolver
        self.issuer = issuer
        self.backend_factory = backend_factory
        self.mode_policy = mode_policy
        self.clock = clock
        self.interval = interval
        self.redactor = redactor or Redactor()
        # Providers whose adapter has a real account probe. Others keep the scope-only check.
        self.probed_providers = probed_providers
        self._next_run: datetime | None = None

    # ---- scheduling -------------------------------------------------------------------------------------
    def maybe_tick(self) -> VerificationResult | None:
        """Run a tick when the interval has passed since the last one. The first call runs immediately."""
        now = self.clock()
        if self._next_run is not None and now < self._next_run:
            return None
        self._next_run = now + self.interval
        return self.tick()

    def tick(self) -> VerificationResult:
        result = VerificationResult()
        for tenant in self.repository.platform.tenants.list():
            if tenant.status == TenantStatus.suspended:
                continue
            outcome = TenantVerification()
            result.tenants[tenant.id] = outcome
            try:
                self._tenant(tenant.id, tenant.status, outcome)
            except Exception as exc:  # noqa: BLE001 - one tenant must not stop the others
                outcome.error = type(exc).__name__
                logger.warning("verification failed for tenant %s: %s", tenant.id, type(exc).__name__)
        return result

    # ---- one tenant -------------------------------------------------------------------------------------
    def _tenant(self, tenant_id: str, status: TenantStatus, outcome: TenantVerification) -> None:
        ctx = TenantContext(tenant_id, VERIFIER_USER, Role.admin, status, ActorType.system)
        tenant_repo = self.repository.for_tenant(ctx)
        for connection in tenant_repo.connections.list():
            if connection.status == ConnectionStatus.pending:
                self._guarded("connection", connection.id, lambda c=connection: self._connection(tenant_repo, c, ctx),
                              outcome, "connections")
        for account in tenant_repo.accounts.list():
            if account.status == ConnectionStatus.pending:
                self._guarded("account", account.id, lambda a=account: self._account(tenant_repo, a, ctx),
                              outcome, "accounts")
        for record in tenant_repo.state_backends.list():
            if record.status == StateBackendStatus.pending:
                self._guarded("state backend", record.id, lambda r=record: self._backend(tenant_repo, r),
                              outcome, "backends")

    @staticmethod
    def _guarded(kind: str, record_id: str, fn: Callable[[], bool], outcome: TenantVerification, counter: str) -> None:
        try:
            if fn():
                setattr(outcome, counter, getattr(outcome, counter) + 1)
        except Exception as exc:  # noqa: BLE001 - one record must not stop the others
            logger.warning("verification of %s %s failed: %s", kind, record_id, type(exc).__name__)

    # ---- connection -------------------------------------------------------------------------------------
    def _scope_check(self, connection: Connection, ctx: TenantContext) -> bool:
        """Scope and backend availability. For ``aws_assume_role`` also the role ARN and the ExternalId."""
        try:
            self.resolver.check(connection.secret_ref, ctx.tenant_id)
            if connection.metadata.get("auth_mode") == ASSUME_ROLE:
                if not connection.metadata.get("role_arn"):
                    return False
                self.resolver.resolve(connection.secret_ref, ctx.tenant_id)  # the value is dropped at once
        except Exception as exc:  # noqa: BLE001 - scope refusal, unavailable backend, missing dependency
            logger.info("connection %s is not usable: %s", connection.id, type(exc).__name__)
            return False
        return True

    def _connection(self, tenant_repo: Any, connection: Connection, ctx: TenantContext) -> bool:
        ok = self._scope_check(connection, ctx)
        tenant_repo.connections.set_status(connection.id, ConnectionStatus.active if ok else ConnectionStatus.failed)
        return True

    # ---- account ----------------------------------------------------------------------------------------
    def _account(self, tenant_repo: Any, account: TenantAccount, ctx: TenantContext) -> bool:
        connection = tenant_repo.connections.get(account.connection_id)
        if connection is not None and connection.status == ConnectionStatus.pending:
            return False  # settled on a later tick, after its connection
        ok = connection is not None and connection.status == ConnectionStatus.active \
            and self._account_ok(connection, account, ctx)
        tenant_repo.accounts.set_status(account.id, ConnectionStatus.active if ok else ConnectionStatus.failed)
        return True

    def _account_ok(self, connection: Connection, account: TenantAccount, ctx: TenantContext) -> bool:
        if connection.provider_id not in self.probed_providers or \
                connection.metadata.get("auth_mode") != ASSUME_ROLE:
            return self._scope_check(connection, ctx)
        ref = ConnectionRef(provider_id=account.provider_id, tenant_id=ctx.tenant_id, account_id=account.external_id,
                            role=connection.metadata.get("role_arn"), region=connection.metadata.get("region"),
                            external_id_ref=connection.secret_ref)
        scoped = self.redactor.fork()
        try:
            adapter = self.registry.get(account.provider_id)
            check = adapter.check_connection(ref, _ContractResolver(self.resolver, scoped))
        except NotImplementedError:
            return self._scope_check(connection, ctx)
        except Exception as exc:  # noqa: BLE001 - never log the text, it may echo provider output
            logger.info("account %s check failed: %s", account.id, type(exc).__name__)
            return False
        return bool(check.ok) and check.account_id in (None, account.external_id)

    # ---- state backend ----------------------------------------------------------------------------------
    def _backend(self, tenant_repo: Any, record: StateBackendRecord) -> bool:
        account = tenant_repo.accounts.get(record.account_id)
        if account is not None and account.status == ConnectionStatus.pending:
            return False  # settled on a later tick, after its account
        now = self.clock()
        if account is None or account.status != ConnectionStatus.active:
            tenant_repo.state_backends.set_status(record.id, StateBackendStatus.failed, now)
            return True
        try:
            backend = self.backend_factory(record, account)
            activate_backend(tenant_repo, record, backend, account, self.resolver, self.mode_policy)
        except StateBackendError as exc:
            logger.info("state backend %s is not active: %s", record.id, type(exc).__name__)
            tenant_repo.state_backends.set_status(record.id, StateBackendStatus.failed, now)
        return True


class CompositeTick:
    """Calls ``maybe_tick`` on each child for the ``scheduled=`` slot of ``Worker``. One failing child does not stop
    the others."""

    def __init__(self, *children: Any) -> None:
        self.children = children

    def maybe_tick(self) -> None:
        for child in self.children:
            try:
                child.maybe_tick()
            except Exception as exc:  # noqa: BLE001
                logger.warning("scheduled task %s failed: %s", type(child).__name__, type(exc).__name__)
