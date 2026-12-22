"""Interfaces that SRE operations need from other workstreams (decisions 2 and 3 in the delivery plan).

``dpe_obs`` defines what it needs and does not import ``dpe_api``. ``repo.audit`` and ``repo.incidents`` from
``InMemoryRepository.for_tenant(ctx)`` and ``AgentService`` satisfy the first, second and last protocols.
"""

from __future__ import annotations
from typing import Any, Protocol
from dpe.tenancy import TenantContext
from dpe_obs.sre.models import ApprovedChangeWindow, ResourceInfo, RunbookJob

__all__ = [
    "AuditSink",
    "ChangeWindowSource",
    "IncidentAnalyzer",
    "IncidentSink",
    "Notifier",
    "ProfileLookup",
    "ResourceLocator",
    "RunbookJob",
    "WorkerQueue",
]


class AuditSink(Protocol):
    def append(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any]) -> Any:
        """Append one audit event."""


class IncidentSink(Protocol):
    def create(self, severity: str, title: str, resource_id: str | None = None, source_ref: str | None = None) -> Any:
        """Open an incident and return it."""

    def get(self, incident_id: str) -> Any:
        """Return the incident or None."""

    def list(self, state: Any = None) -> list[Any]:
        """Return incidents, optionally by state."""


class ProfileLookup(Protocol):
    def allows_standing_approvals(self, ctx: TenantContext, environment_id: str) -> bool:
        """False for an unknown environment, so production and unknown environments fail closed."""
        ...


class ChangeWindowSource(Protocol):
    def approved_windows(self, ctx: TenantContext) -> list[ApprovedChangeWindow]:
        """Approved change windows of the tenant."""


class ResourceLocator(Protocol):
    def locate(self, ctx: TenantContext, resource_id: str) -> ResourceInfo | None:
        """Environment and resource type of a resource, or None."""


class Notifier(Protocol):
    def notify(self, ctx: TenantContext, user_id: str, subject: str, body: str) -> None:
        """Send one message to a user."""


class IncidentAnalyzer(Protocol):
    def run(self, agent_type: str, task_input: dict[str, Any], ctx: TenantContext) -> Any:
        """Returns an object with ``.output`` (a dict with ``causes``)."""
        ...


class WorkerQueue(Protocol):
    def enqueue_runbook(self, ctx: TenantContext, job: RunbookJob) -> str:
        """Queue the job for a worker and return the job id. The worker re-verifies ``standing_approval_id``."""
        ...
