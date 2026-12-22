"""Dependencies of the incident routes. Tests override these through ``app.dependency_overrides``."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from fastapi import Depends

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.registry import AgentRegistry
from dpe_agents.remediation import RemediationAgent
from dpe_agents.service import AgentService
from dpe_api.dependencies import get_redactor, get_repository
from dpe_api.incidents.clearance import GatewayObservation, ObservationSource
from dpe_obs.models import GatewayResult, HealthStatus, TimeRange


class HealthGateway(Protocol):
    """The slice of the ObservabilityGateway the incident routes read."""

    def health(self, ctx: TenantContext, resource_ids: list[str],
               range: TimeRange) -> GatewayResult[list[HealthStatus]]:
        ...


class DegradedGateway:
    """Default until DataObs is wired into the API: every read reports ``degraded``, never invented data."""

    def health(self, ctx: TenantContext, resource_ids: list[str], range: TimeRange) -> GatewayResult[Any]:
        return GatewayResult(data=None, observability_status="degraded")


_default_gateway = DegradedGateway()


def get_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(timezone.utc)


def get_gateway() -> HealthGateway:
    return _default_gateway


def get_agent_service(repo: Any = Depends(get_repository), redactor: Redactor = Depends(get_redactor)) -> AgentService:
    registry = AgentRegistry()
    registry.register(IncidentAnalysisAgent())
    registry.register(RemediationAgent())
    return AgentService(registry, repo, redactor)


def get_observation_source(gateway: HealthGateway = Depends(get_gateway)) -> ObservationSource:
    return GatewayObservation(gateway)
