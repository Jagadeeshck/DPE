"""Clearance: an incident is ``cleared`` only after the observation window, and only on healthy evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from dpe.tenancy import TenantContext
from dpe_obs.models import TimeRange
from dpe_store.models import IncidentState, RunAction, RunStatus

DEFAULT_WINDOW_SECONDS = 900
WINDOW_SETTING = "incident_observation_window_seconds"


class NoCompletedRemediationError(Exception):
    """The incident has no succeeded apply run."""


class ObservationSource(Protocol):
    """True when the resource is healthy, False when it is not, None when there is no evidence."""

    def is_healthy(self, ctx: TenantContext, resource_id: str | None, since: datetime, now: datetime) -> bool | None:
        ...


class GatewayObservation:
    """Adapter over ``ObservabilityGateway.health``. A degraded gateway or missing evidence answers None."""

    def __init__(self, gateway: Any) -> None:
        self.gateway = gateway

    def is_healthy(self, ctx: TenantContext, resource_id: str | None, since: datetime, now: datetime) -> bool | None:
        if not resource_id:
            return None
        try:
            result = self.gateway.health(ctx, [resource_id], TimeRange(start=since, end=now))
        except Exception:  # noqa: BLE001 - the gateway must never break the flow
            return None
        if result.observability_status != "ok" or not result.data:
            return None
        state = result.data[0].state
        if state == "healthy":
            return True
        if state in ("degraded", "unhealthy"):
            return False
        return None


@dataclass(frozen=True)
class ClearanceResult:
    status: str  # observing | cleared | not_cleared | unknown
    run_id: str
    observe_until: datetime | None = None


def window_seconds(settings: dict[str, Any]) -> int:
    value = settings.get(WINDOW_SETTING, DEFAULT_WINDOW_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return DEFAULT_WINDOW_SECONDS
    return value


def evaluate_clearance(ctx: TenantContext, tenant_repo: Any, incident: Any, source: ObservationSource, now: datetime,
                       window: int) -> ClearanceResult:
    applies = [r for r in tenant_repo.runs.list(status=RunStatus.succeeded)
               if r.incident_id == incident.id and r.action == RunAction.apply]
    if not applies:
        raise NoCompletedRemediationError()
    apply_run = max(applies, key=lambda r: r.updated_at)
    if incident.state == IncidentState.cleared:
        return ClearanceResult("cleared", apply_run.id)
    observe_until = apply_run.updated_at + timedelta(seconds=window)
    if now < observe_until:
        return ClearanceResult("observing", apply_run.id, observe_until)
    healthy = source.is_healthy(ctx, incident.resource_id, apply_run.updated_at, now)
    if healthy is None:
        return ClearanceResult("unknown", apply_run.id)
    remediation = next((r for r in tenant_repo.remediations.list(incident.id)
                        if r.state == "selected" and r.run_id == apply_run.plan_run_id), None)
    if healthy:
        tenant_repo.incidents.set_state(incident.id, IncidentState.cleared)
        tenant_repo.audit.append("incident.cleared", "incident", incident.id, {"run_id": apply_run.id})
        if remediation is not None:
            tenant_repo.remediations.set_outcome(remediation.id, "cleared")
        return ClearanceResult("cleared", apply_run.id)
    if remediation is not None:
        tenant_repo.remediations.set_outcome(remediation.id, "not_cleared")
    return ClearanceResult("not_cleared", apply_run.id)
