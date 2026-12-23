"""Scheduled worker tasks that are not run-based jobs: access grants, revokes, sweeps and incident clearance.

``Worker.run_forever`` calls ``ScheduledTasks.maybe_tick`` on an interval (injectable clock, no Job rows). This is the
only place where connector code runs and where connector secrets are resolved: the API process only changes state.
Every tenant gets its own ``AccessService.for_job()`` copy (own Redactor fork) and a system TenantContext, so a
secret value resolved for one tenant is never registered in another tenant's scrubbing state.

Per tenant, per tick:
* active tenant: grant ``approved`` requests (this is also the retry after ``ConnectorUnavailable``), process
  ``revoke_requested_at`` grants, sweep expiry and reviews, evaluate incident clearance;
* suspended tenant: only remove expired, unreviewed or revoke-requested permissions and audit the decision.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from dpe.tenancy import TenantContext, TenantStatus
from dpe_api.access.service import WORKER_USER, AccessService, system_ctx
from dpe_api.incidents.clearance import (
    NoCompletedRemediationError, ObservationSource, evaluate_clearance, window_seconds,
)
from dpe_store.models import IncidentState
from dpe_worker.queue import Clock, utcnow

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = timedelta(seconds=30)


@dataclass
class TenantTickResult:
    granted: int = 0
    revoked: int = 0
    expired: int = 0
    review_due: int = 0
    failed: int = 0
    cleared: int = 0
    error: str | None = None


@dataclass
class TickResult:
    tenants: dict[str, TenantTickResult] = field(default_factory=dict)


class ScheduledTasks:
    def __init__(self, repository: Any, access: AccessService, observation: ObservationSource | None = None,
                 clock: Clock = utcnow, interval: timedelta = DEFAULT_INTERVAL) -> None:
        self.repository = repository
        self.access = access
        self.observation = observation
        self.clock = clock
        self.interval = interval
        self._next_run: datetime | None = None

    # ---- scheduling -------------------------------------------------------------------------------------
    def maybe_tick(self) -> TickResult | None:
        """Run a tick when the interval has passed since the last one. The first call runs immediately."""
        now = self.clock()
        if self._next_run is not None and now < self._next_run:
            return None
        self._next_run = now + self.interval
        return self.tick()

    def tick(self) -> TickResult:
        result = TickResult()
        for tenant in self.repository.platform.tenants.list():
            outcome = TenantTickResult()
            result.tenants[tenant.id] = outcome
            try:
                self._tenant(tenant.id, tenant.status, outcome)
            except Exception as exc:  # noqa: BLE001 - one tenant must not stop the others
                outcome.error = type(exc).__name__
                logger.warning("scheduled tasks failed for tenant %s: %s", tenant.id, type(exc).__name__)
        return result

    # ---- one tenant -------------------------------------------------------------------------------------
    def _tenant(self, tenant_id: str, status: TenantStatus, outcome: TenantTickResult) -> None:
        service = self.access.for_job()
        ctx = system_ctx(tenant_id, status, WORKER_USER)
        now = self.clock()
        if status == TenantStatus.suspended:
            swept = service.sweep_suspended(ctx, now)
            outcome.expired, outcome.revoked, outcome.failed = swept.expired, swept.revoked, swept.failed
            return
        outcome.granted = service.grant_approved(ctx)
        outcome.revoked = service.process_revoke_requests(ctx)
        swept = service.sweep(ctx, now)
        outcome.expired += swept.expired
        outcome.revoked += swept.revoked
        outcome.review_due = swept.review_due
        outcome.failed = swept.failed
        outcome.cleared = self._clearance(ctx, now)

    def _clearance(self, ctx: TenantContext, now: datetime) -> int:
        if self.observation is None:
            return 0
        tenant_repo = self.repository.for_tenant(ctx)
        tenant = self.repository.platform.tenants.get(ctx.tenant_id)
        window = window_seconds(tenant.settings if tenant is not None else {})
        cleared = 0
        for incident in tenant_repo.incidents.list():
            if incident.state == IncidentState.cleared:
                continue
            try:
                outcome = evaluate_clearance(ctx, tenant_repo, incident, self.observation, now, window)
            except NoCompletedRemediationError:
                continue
            except Exception as exc:  # noqa: BLE001 - one incident must not stop the others
                logger.warning("clearance failed for incident %s: %s", incident.id, type(exc).__name__)
                continue
            if outcome.status == "cleared":
                cleared += 1
        return cleared
