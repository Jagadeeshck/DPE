"""Dependencies of the governance layer: injectable clock, ticket client factory and notifier."""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from fastapi import Depends
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_secret_resolver, get_tenant_state
from dpe_api.governance.service import GovernanceService
from dpe_api.governance.servicenow.client import SafeHttpsTransport, ServiceNowTableClient, Transport
from dpe_api.governance.servicenow.hosts import url_host_allowed
from dpe_api.governance.servicenow.mapping import SERVICENOW, ServiceNowMapping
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


def build_ticket_client_factory(
    resolver_getter: Callable[[], SecretResolver] = get_secret_resolver, transport: Transport | None = None
) -> Callable[[Any, TenantContext], Any | None]:
    """Factory of the tenant's ServiceNow client, or None when the tenant has no integration.

    The token is resolved from the integration's SecretRef inside each call, with the caller's tenant id.
    """

    def factory(tenant_repo: Any, ctx: TenantContext) -> Any | None:
        record = tenant_repo.integrations.get(SERVICENOW)
        if record is None or not url_host_allowed(record.config["instance_url"]):
            return None
        resolver = resolver_getter()

        def token() -> str:
            return resolver.resolve(record.secret_ref, ctx.tenant_id).reveal()

        return ServiceNowTableClient(
            record.config["instance_url"],
            token,
            transport or SafeHttpsTransport(),
            ServiceNowMapping.from_config(record.config),
        )

    return factory


@dataclass
class GovernanceServices:
    clock: Callable[[], datetime] = _utcnow
    # ticket_client_factory(tenant_repo, ctx) returns a TicketClient, or None when no ticket system is configured.
    ticket_client_factory: Callable[[Any, TenantContext], Any | None] = field(
        default_factory=build_ticket_client_factory
    )
    notifier: Notifier = field(default_factory=NoopNotifier)
    # Display-only cache of ticket checks (key: tenant, change request, ticket) so reads do not call ServiceNow each
    # time. The apply path never reads it. Entries live ``ticket_cache_seconds`` of monotonic time.
    ticket_cache_seconds: float = 15.0
    ticket_cache: dict[tuple[str, str, str], tuple[float, Any]] = field(default_factory=dict)


_services = GovernanceServices()


def get_governance_services() -> GovernanceServices:
    return _services


def get_governance(
    ctx: TenantContext = Depends(tenant_ctx),
    repo: Any = Depends(get_repository),
    state: TenantState = Depends(get_tenant_state),
    services: GovernanceServices = Depends(get_governance_services),
    redactor: Redactor = Depends(get_redactor),
) -> GovernanceService:
    return GovernanceService(repo, repo.for_tenant(ctx), ctx, state, services, redactor)


def build_governance_for_job(
    repository: Any,
    tenant_id: str,
    resolver: SecretResolver,
    redactor: Redactor | None = None,
    services: GovernanceServices | None = None,
    state: TenantState | None = None,
) -> GovernanceService | None:
    """Build a tenant-bound ``GovernanceService`` outside FastAPI, for the worker and the scheduled worker.

    The context is a system context of the tenant (current status), so the service reads and writes only that
    tenant's records. The ServiceNow token is resolved with ``resolver`` inside each ticket call, with the tenant id.
    The worker process has no API memory: ``state`` is empty and evidence falls back to the policy results stored
    on the change request. Returns None for an unknown tenant.
    """
    from dpe_api.access.service import WORKER_USER, system_ctx

    tenant = repository.platform.tenants.get(tenant_id)
    if tenant is None:
        return None
    ctx = system_ctx(tenant_id, tenant.status, WORKER_USER)
    services = services or GovernanceServices(ticket_client_factory=build_ticket_client_factory(lambda: resolver))
    return GovernanceService(
        repository, repository.for_tenant(ctx), ctx, state or TenantState(), services, redactor or Redactor()
    )
