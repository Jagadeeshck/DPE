"""Backend activation and mode restriction (invariants 5 and 6)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable

from dpe.secrets import SecretResolver
from dpe_state.models import BackendCheck, StateBackendError, StrategyNotAllowedError
from dpe_store.models import (
    StateBackendRecord, StateBackendStatus, StateBackendStrategy, Tenant, TenantAccount,
)

if TYPE_CHECKING:
    from dpe_store.protocol import TenantRepository

    from dpe_state.backends import StateBackend


def tenant_is_poc(tenant: Tenant) -> bool:
    """A tenant is a proof-of-concept tenant when ``settings["poc"]`` is exactly ``True``."""
    return tenant.settings.get("poc") is True


def _never_poc(_tenant_id: str) -> bool:
    return False


@dataclass(frozen=True)
class ModePolicy:
    """``platform_managed`` is allowed only in development mode or for a PoC tenant. Other strategies always are."""
    dev_mode: bool = False
    poc_lookup: Callable[[str], bool] = _never_poc

    def allows(self, strategy: StateBackendStrategy | str, tenant_id: str) -> bool:
        if StateBackendStrategy(strategy) != StateBackendStrategy.platform_managed:
            return True
        return self.dev_mode is True or self.poc_lookup(tenant_id) is True

    def require(self, strategy: StateBackendStrategy | str, tenant_id: str) -> None:
        if not self.allows(strategy, tenant_id):
            raise StrategyNotAllowedError(
                f"state backend strategy '{StateBackendStrategy(strategy).value}' is allowed only in development "
                "mode or for a proof-of-concept tenant")


def status_from_check(check: BackendCheck) -> StateBackendStatus:
    """``active`` only when access, lock and encryption all pass."""
    return StateBackendStatus.active if check.passed else StateBackendStatus.failed


def activate_backend(repo_tenant: "TenantRepository", record: StateBackendRecord, backend: "StateBackend",
                     account: TenantAccount, resolver: SecretResolver, policy: ModePolicy) -> StateBackendRecord:
    """Verify ``backend`` and persist ``active`` or ``failed``.

    A strategy the mode policy refuses raises ``StrategyNotAllowedError`` before ``verify`` is called.
    """
    policy.require(record.strategy, record.tenant_id)
    check = backend.verify(account, resolver)
    updated = repo_tenant.state_backends.set_status(record.id, status_from_check(check), datetime.now(timezone.utc))
    if updated is None:
        raise StateBackendError("state backend not found")
    return updated
