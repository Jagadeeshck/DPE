"""Night_Shift scheduler (requirements 20.8 to 20.12).

Outside business hours it triages each open incident that has not been triaged yet. A runbook is queued on the
``WorkerQueue`` only when ``authorize_runbook_action`` allows it, after one use of the standing approval is consumed.
Everything else is escalated to a person. Night_Shift never runs an action itself and never calls an agent for
execution: the analyzer only reads and generates.
"""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo
from pydantic import BaseModel, Field
from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_obs.models import FieldFilter, Query, TimeRange
from dpe_obs.sre.approvals import authorize_runbook_action
from dpe_obs.sre.handover import build_handover
from dpe_obs.sre.models import HandoverReport, RunbookAction, RunbookJob, TriageRecord
from dpe_obs.sre.oncall import resolve_oncall
from dpe_obs.sre.protocols import (
    AuditSink,
    IncidentAnalyzer,
    IncidentSink,
    Notifier,
    ProfileLookup,
    ResourceLocator,
    WorkerQueue,
)
from dpe_obs.sre.runbooks import RunbookCatalog

logger = logging.getLogger(__name__)
_REDACTOR = Redactor()
EVIDENCE_LOOKBACK_MINUTES = 60


class NightShiftConfig(BaseModel):
    enabled: bool = False
    timezone: str = "UTC"
    business_start: time = time(9, 0)
    business_end: time = time(17, 0)
    business_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])  # Monday is 0


def is_outside_business_hours(config: NightShiftConfig, now: datetime) -> bool:
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(ZoneInfo(config.timezone))
    if local.weekday() not in config.business_days:
        return True
    return not (config.business_start <= local.time() < config.business_end)


@dataclass
class TickResult:
    triaged: list[str] = field(default_factory=list)
    handover: HandoverReport | None = None


@dataclass
class NightShiftScheduler:
    """``repo`` is the tenant view from ``InMemorySreRepository.for_tenant(ctx)``; ``gateway`` provides ``metrics``."""

    ctx: TenantContext
    config: NightShiftConfig
    analyzer: IncidentAnalyzer
    incidents: IncidentSink
    gateway: Any
    runbooks: RunbookCatalog
    profiles: ProfileLookup
    locator: ResourceLocator
    worker_queue: WorkerQueue
    notifier: Notifier
    audit: AuditSink
    repo: Any
    triage: Any = None  # ``StoreTriage`` for persistent reservations; defaults to ``repo.triage`` (in memory)

    def tick(self, now: datetime) -> TickResult:
        result = TickResult()
        if not self.config.enabled:
            return result
        if is_outside_business_hours(self.config, now):
            if self.repo.get_shift_start() is None:
                self.repo.set_shift_start(now)
            for incident in self.incidents.list():
                if _state(incident) == "open" and self._triage_store().get(incident.id) is None:
                    if self._triage_safely(incident, now):
                        result.triaged.append(incident.id)
            return result
        start = self.repo.get_shift_start()
        if start is not None:
            # The id comes from the stored shift start, so two processes ending the same shift write one report.
            report_id = f"shift-{start.isoformat()}"
            existing = self.repo.handover_reports.get(report_id)
            if existing is None:
                report = build_handover(start, now, self._triage_store().list(), self.incidents.list())
                existing = self.repo.handover_reports.create(report.model_copy(update={"id": report_id}))
            result.handover = existing
            self.repo.set_shift_start(None)
        return result

    # -- one incident -----------------------------------------------------------------------------------------
    def _triage_safely(self, incident: Any, now: datetime) -> bool:
        """One incident must not stop the others. After an unexpected failure the reserved incident is completed
        with a pending decision, so it is neither retried (no second enqueue) nor left reserved forever."""
        try:
            return self._triage(incident, now)
        except Exception as exc:  # noqa: BLE001
            logger.warning("night shift triage failed (%s) for incident %s", type(exc).__name__, incident.id)
            try:
                self._triage_store().create(
                    TriageRecord(
                        id=incident.id,
                        triaged_at=now,
                        summary="triage failed",
                        pending_decisions=[f"incident {incident.id}: triage failed, review manually"],
                    )
                )
            except Exception as inner:  # noqa: BLE001
                logger.warning("night shift triage record failed (%s)", type(inner).__name__)
            return False

    def _triage_store(self) -> Any:
        return self.triage if self.triage is not None else self.repo.triage

    def _reserve(self, incident: Any, now: datetime) -> bool:
        """Claim the incident before anything is enqueued. False when it is already triaged or reserved."""
        store = self._triage_store()
        reserve = getattr(store, "reserve", None)
        if reserve is not None:
            return bool(reserve(incident.id, now))
        if store.get(incident.id) is not None:
            return False
        store.create(TriageRecord(id=incident.id, triaged_at=now, summary="reserved"))
        return True

    def _triage(self, incident: Any, now: datetime) -> bool:
        """Returns False when another tick already holds the reservation. The reservation is written before the
        runbook is enqueued; an audit or notification failure afterwards leaves it in place, so the next tick
        cannot enqueue the same incident again."""
        if not self._reserve(incident, now):
            return False
        ctx = self.ctx
        suspended = ctx.is_suspended
        causes = [] if suspended else self._analyze(incident, now)
        summary = "; ".join(str(c.get("description", "")) for c in causes) or "No cause identified"
        kinds = [str(c.get("kind")) for c in causes if c.get("kind")]
        schedules = sorted(self.repo.oncall_schedules.list(), key=lambda s: s.id)
        resolution = resolve_oncall(schedules[0], now) if schedules else None
        primary = resolution.primary if resolution else None
        fallback = resolution.escalation[0] if resolution and resolution.escalation else None
        recipient = primary or fallback
        actions: list[str] = []
        pending: list[str] = []
        escalation_reason: str | None = None
        job_id: str | None = None
        runbook_id: str | None = None
        if suspended:
            escalation_reason = "tenant_suspended"
        else:
            runbook = next((r for r in (self.runbooks.for_cause(k) for k in kinds) if r is not None), None)
            info = self.locator.locate(ctx, incident.resource_id) if incident.resource_id else None
            if runbook is None:
                escalation_reason = "no_runbook_for_cause"
            elif info is None:
                escalation_reason = "resource_not_found"
            else:
                runbook_id = runbook.id
                action = RunbookAction(
                    environment_id=info.environment_id,
                    resource_type=info.resource_type,
                    runbook_id=runbook.id,
                    risk=runbook.risk,
                )
                allows = self.profiles.allows_standing_approvals(ctx, info.environment_id)
                decision = authorize_runbook_action(action, self.repo.standing_approvals.list(), allows, now)
                consumed = (
                    self.repo.standing_approvals.consume(decision.approval_id, now)
                    if decision.executed and decision.approval_id
                    else None
                )
                if not decision.executed:
                    escalation_reason = decision.reason
                elif consumed is None:
                    escalation_reason = "standing_approval_exhausted"
                else:
                    job = RunbookJob(
                        tenant_id=ctx.tenant_id,
                        incident_id=incident.id,
                        runbook_id=runbook.id,
                        kind=runbook.kind,
                        action=runbook.action,
                        params=dict(runbook.params),
                        environment_id=info.environment_id,
                        resource_id=incident.resource_id,
                        resource_type=info.resource_type,
                        risk=runbook.risk,
                        standing_approval_id=consumed.id,
                    )
                    try:
                        job_id = self.worker_queue.enqueue_runbook(ctx, job)
                    except Exception as exc:  # noqa: BLE001 - recorded as an escalation, never raised
                        detail = _REDACTOR.scrub_text(str(exc))
                        logger.warning("runbook enqueue failed (%s): %s", type(exc).__name__, detail)
                        escalation_reason = "enqueue_failed"
        if job_id is not None and runbook_id is not None:
            actions.append(f"incident {incident.id}: runbook {runbook_id} enqueued as job {job_id}")
            self.audit.append(
                "nightshift.runbook.enqueued",
                "incident",
                incident.id,
                {
                    "runbook_id": runbook_id,
                    "job_id": job_id,
                    "user_id": ctx.user_id,
                },
            )
        if escalation_reason is not None:
            actions.append(f"incident {incident.id}: escalated to {recipient or 'nobody'} ({escalation_reason})")
            pending.append(f"incident {incident.id}: decision needed, escalated ({escalation_reason})")
            self.audit.append(
                "nightshift.escalated",
                "incident",
                incident.id,
                {
                    "reason": escalation_reason,
                    "user_id": recipient,
                },
            )
        self.audit.append("nightshift.triage", "incident", incident.id, {"cause_kinds": kinds})
        if recipient is None:
            pending.append(f"incident {incident.id}: no on-call or escalation user is configured")
        else:
            subject = f"[{'escalated' if escalation_reason else 'triaged'}] {incident.title}"
            outcome = f"escalated: {escalation_reason}" if escalation_reason else f"runbook {runbook_id} enqueued"
            body = f"Incident {incident.id}\nAnalysis: {summary}\nOutcome: {outcome}"
            try:
                self.notifier.notify(ctx, recipient, subject, body)
            except Exception as exc:  # noqa: BLE001 - a notification failure becomes a pending decision
                logger.warning("notification failed (%s): %s", type(exc).__name__, _REDACTOR.scrub_text(str(exc)))
                pending.append(f"incident {incident.id}: notification to {recipient} failed, contact them directly")
        self._triage_store().create(
            TriageRecord(
                id=incident.id,
                triaged_at=now,
                cause_kinds=kinds,
                summary=summary,
                actions=actions,
                pending_decisions=pending,
            )
        )
        return True

    def _analyze(self, incident: Any, now: datetime) -> list[dict[str, Any]]:
        try:
            evidence = self._evidence(incident, now)
            task = self.analyzer.run(
                "incident_analysis",
                {"incident_id": incident.id, "title": incident.title, "evidence": evidence},
                self.ctx,
            )
            causes = (task.output or {}).get("causes", [])
            return [c for c in causes if isinstance(c, dict)]
        except Exception as exc:  # noqa: BLE001 - analysis failure leads to escalation, not a crash
            logger.warning("incident analysis failed (%s): %s", type(exc).__name__, _REDACTOR.scrub_text(str(exc)))
            return []

    def _evidence(self, incident: Any, now: datetime) -> list[dict[str, str]]:
        if not incident.resource_id:
            return []
        query = Query(
            filters=[FieldFilter(field="dpe.resource_id", values=[incident.resource_id])],
            time_range=TimeRange(start=now - timedelta(minutes=EVIDENCE_LOOKBACK_MINUTES), end=now),
            size=50,
        )
        result = self.gateway.metrics(self.ctx, query)
        points = result.data.points if result.data is not None else []
        evidence = []
        for doc in points:
            metric = doc.get("metric")
            if not metric:
                continue
            evidence.append(
                {
                    "source": str(doc.get("dpe.component") or "dataobs"),
                    "time": str(doc.get("@timestamp", "")),
                    "metric": str(metric),
                    "value": "" if doc.get("value") is None else str(doc.get("value")),
                }
            )
        return evidence


def _state(incident: Any) -> Any:
    return getattr(incident.state, "value", incident.state)
