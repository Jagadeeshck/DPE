"""Dependencies of the governance layer: injectable clock, ticket client factory and notifier."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from fastapi import Depends
from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_tenant_state
from dpe_api.governance.service import GovernanceService
from dpe_api.guards import tenant_ctx
from dpe_api.tenant_state import TenantState
class Notifier(Protocol):
    """Channel notification (WS7 provides the real channels)."""
    def notify(self, event: str, payload: dict[str, Any]) -> None: ...
class NoopNotifier:
    def notify(self, event: str, payload: dict[str, Any]) -> None:
        return None
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)
def _no_ticket_client(tenant_repo: Any, ctx: TenantContext) -> Any | None:
    return None
@dataclass
class GovernanceServices:
    clock: Callable[[], datetime] = _utcnow
    # ticket_client_factory(tenant_repo, ctx) returns a TicketClient, or None when no ticket system is configured.
    ticket_client_factory: Callable[[Any, TenantContext], Any | None] = _no_ticket_client
    notifier: Notifier = field(default_factory=NoopNotifier)
_services = GovernanceServices()
def get_governance_services() -> GovernanceServices:
    return _services
def get_governance(ctx: TenantContext = Depends(tenant_ctx), repo: Any = Depends(get_repository),
                   state: TenantState = Depends(get_tenant_state),
                   services: GovernanceServices = Depends(get_governance_services),
                   redactor: Redactor = Depends(get_redactor)) -> GovernanceService:
    return GovernanceService(repo, repo.for_tenant(ctx), ctx, state, services, redactor)
