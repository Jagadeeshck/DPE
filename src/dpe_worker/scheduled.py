"""Scheduled worker tasks that are not run-based jobs: access grants, revokes, sweeps and incident clearance.

``Worker.run_forever`` calls ``ScheduledTasks.maybe_tick`` on an interval (injectable clock, no Job rows). This is the
only place where connector code runs and where connector secrets are resolved: the API process only changes state.
Every tenant gets its own ``AccessService.for_job()`` copy (own Redactor fork) and a system TenantContext, so a
secret value resolved for one tenant is never registered in another tenant's scrubbing state.

Per tenant, per tick:
* active tenant: re-apply SLOs, alert rules and anomaly jobs whose Kibana sync failed (``sre_sync``, with backoff),
  grant ``approved`` requests (this is also the retry after ``ConnectorUnavailable``), process
  ``revoke_requested_at`` grants, sweep expiry and reviews, evaluate incident clearance, and (every
  ``alert_poll_interval``, when an alert source is wired) pull Kibana alerts as a catch-up for lost webhook signals;
* suspended tenant: only remove expired, unreviewed or revoke-requested permissions and audit the decision.

Night_Shift: when a ``nightshift`` task set is given, every tenant that enabled it (tenant settings key ``night_shift``)
is triaged outside its business hours and gets its handover at the end of the shift, every ``nightshift_interval``.
It runs for suspended tenants too, which are only escalated: nothing is queued or executed. The step has its own
error handling, so a failing tenant is counted and logged by exception type and never stops the others.

Governance catch-up: when a ``governance`` factory is given, every tenant also gets ``GovernanceService.reconcile``
(close change requests whose apply run ended, store evidence, retry ServiceNow updates, flag overdue break-glass
tickets). It is idempotent. It also runs for suspended tenants because it is bookkeeping of work that was approved
and started before the suspension, not a user write; a store refusal is audited by the service and retried later.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from dpe.tenancy import TenantContext, TenantStatus
from dpe_api.access.service import WORKER_USER, AccessService, system_ctx
from dpe_api.incidents.clearance import (
    NoCompletedRemediationError, ObservationSource, evaluate_clearance, window_seconds,
)
from dpe_store.models import IncidentState
from dpe_worker.queue import Clock, utcnow

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = timedelta(seconds=30)
DEFAULT_ALERT_POLL_INTERVAL = timedelta(seconds=300)


@dataclass
class TenantTickResult:
    granted: int = 0
    revoked: int = 0
    expired: int = 0
    review_due: int = 0
    failed: int = 0
    cleared: int = 0
    alerts_opened: int = 0
    reconciled: int = 0
    sre_retried: int = 0
    nightshift_triaged: int = 0
    nightshift_errors: int = 0
    error: str | None = None


@dataclass
class TickResult:
    tenants: dict[str, TenantTickResult] = field(default_factory=dict)


class ScheduledTasks:
    def __init__(self, repository: Any, access: AccessService | None, observation: ObservationSource | None = None,
                 clock: Clock = utcnow, interval: timedelta = DEFAULT_INTERVAL, alert_source: Any = None,
                 alert_poll_interval: timedelta = DEFAULT_ALERT_POLL_INTERVAL,
                 governance: Callable[[str], Any] | None = None, sre_sync: Any = None,
                 nightshift: Any = None, nightshift_interval: timedelta = DEFAULT_INTERVAL) -> None:
        self.nightshift = nightshift
        self.nightshift_interval = nightshift_interval
        self._next_nightshift: datetime | None = None
        self.repository = repository
        self.sre_sync = sre_sync
        self.governance = governance
        self.access = access
        self.observation = observation
        self.clock = clock
        self.interval = interval
        self.alert_source = alert_source
        self.alert_poll_interval = alert_poll_interval
        self._next_run: datetime | None = None
        self._next_alert_poll: datetime | None = None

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
        now = self.clock()
        poll_alerts = self.alert_source is not None and (self._next_alert_poll is None or now >= self._next_alert_poll)
        if poll_alerts:
            self._next_alert_poll = now + self.alert_poll_interval
        run_nightshift = self.nightshift is not None and (
            self._next_nightshift is None or now >= self._next_nightshift)
        if run_nightshift:
            self._next_nightshift = now + self.nightshift_interval
        for tenant in self.repository.platform.tenants.list():
            outcome = TenantTickResult()
            result.tenants[tenant.id] = outcome
            try:
                self._tenant(tenant.id, tenant.status, outcome)
                if tenant.status != TenantStatus.suspended:
                    outcome.sre_retried = self._sre_retry(tenant.id, tenant.status)
                if poll_alerts and tenant.status != TenantStatus.suspended:
                    outcome.alerts_opened = self._poll_alerts(tenant.id, tenant.status)
            except Exception as exc:  # noqa: BLE001 - one tenant must not stop the others
                outcome.error = type(exc).__name__
                logger.warning("scheduled tasks failed for tenant %s: %s", tenant.id, type(exc).__name__)
            if run_nightshift:
                try:
                    outcome.nightshift_triaged = self.nightshift.tick(
                        tenant, system_ctx(tenant.id, tenant.status, WORKER_USER), now)
                except Exception as exc:  # noqa: BLE001 - one tenant's Night_Shift must not stop the others
                    outcome.nightshift_errors += 1
                    outcome.error = outcome.error or type(exc).__name__
                    logger.warning("night shift failed for tenant %s: %s", tenant.id, type(exc).__name__)
            try:
                self._reconcile(tenant.id, outcome)
            except Exception as exc:  # noqa: BLE001 - a governance failure is retried on the next tick
                outcome.error = outcome.error or type(exc).__name__
                logger.warning("governance reconcile failed for tenant %s: %s", tenant.id, type(exc).__name__)
        return result

    # ---- one tenant -------------------------------------------------------------------------------------
    def _tenant(self, tenant_id: str, status: TenantStatus, outcome: TenantTickResult) -> None:
        if self.access is None:  # governance catch-up only
            return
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

    def _poll_alerts(self, tenant_id: str, status: TenantStatus) -> int:
        """Catch-up poll: pull the tenant's alerts so a lost Kibana webhook signal does not lose an incident."""
        from dpe.secrets import Redactor
        from dpe_api.incidents.alert_signal import pull_and_sync
        ctx = system_ctx(tenant_id, status, WORKER_USER)
        result = pull_and_sync(ctx, self.repository, self.alert_source, None, Redactor(), None, self.observation,
                               self.clock())
        return result.opened
    def _sre_retry(self, tenant_id: str, status: TenantStatus) -> int:
        """Re-apply this tenant's failed SRE syncs. A failure of one item is recorded on it by ``SreSync``."""
        if self.sre_sync is None:
            return 0
        return len(self.sre_sync.retry(system_ctx(tenant_id, status, WORKER_USER)))
    def _reconcile(self, tenant_id: str, outcome: TenantTickResult) -> None:
        if self.governance is None:
            return
        service = self.governance(tenant_id)
        if service is not None:
            outcome.reconciled = service.reconcile()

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


class GovernanceCatchUp:
    """Only the governance reconcile, on an interval, for workers that do not run the full ``ScheduledTasks``.

    Retries ServiceNow updates and closes change requests whose finalize after the run did not complete.
    """

    def __init__(self, repository: Any, governance: Callable[[str], Any], clock: Clock = utcnow,
                 interval: timedelta = DEFAULT_INTERVAL) -> None:
        self._tasks = ScheduledTasks(repository, None, clock=clock, interval=interval, governance=governance)

    def maybe_tick(self) -> TickResult | None:
        return self._tasks.maybe_tick()

    def tick(self) -> TickResult:
        return self._tasks.tick()
