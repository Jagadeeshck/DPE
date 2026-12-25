"""Alert_Zero grouping, suppression and metrics (requirements 20.5 to 20.7)."""

from __future__ import annotations
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from dpe.tenancy import TenantContext
from dpe_obs.sre.models import Alert, AlertZeroMetrics, ApprovedChangeWindow
from dpe_obs.sre.protocols import AuditSink, ChangeWindowSource, IncidentSink

DEFAULT_GROUPING_WINDOW = timedelta(minutes=15)


def fingerprint(alert: Alert) -> str:
    """sha256 of rule id, resource id and symptom key."""
    return hashlib.sha256("\x1f".join((alert.rule_id, alert.resource_id, alert.symptom_key)).encode()).hexdigest()


@dataclass
class AlertGroup:
    fingerprint: str
    incident_id: str
    count: int
    first_seen: datetime
    last_seen: datetime


@dataclass(frozen=True)
class SuppressedAlert:
    alert: Alert
    reason: str
    window_id: str


@dataclass
class AlertCorrelator:
    """Groups alerts of one tenant. A group is the alerts with one fingerprint where each gap to the previous one is
    at most ``window``. Each group opens exactly one Incident through ``incidents``; later alerts raise its counter.
    """

    ctx: TenantContext
    incidents: IncidentSink
    change_windows: ChangeWindowSource
    audit: AuditSink
    window: timedelta = DEFAULT_GROUPING_WINDOW
    groups: list[AlertGroup] = field(default_factory=list)
    suppressed: list[SuppressedAlert] = field(default_factory=list)
    volume: int = 0
    store: Any = None  # ``tenant_repo.sre``: when set, groups and counters are loaded from and saved to it
    _suppressed_total: int = 0

    def _reload(self) -> None:
        state = self.store.state_get()
        self.volume, self._suppressed_total = state.alert_volume, state.alert_suppressed
        self.groups = [AlertGroup(r.body["fingerprint"], r.body["incident_id"], int(r.body["count"]),
                                  datetime.fromisoformat(r.body["first_seen"]),
                                  datetime.fromisoformat(r.body["last_seen"]))
                       for r in self.store.record_list("alert_group")]

    def _save_group(self, group: AlertGroup) -> None:
        self.store.record_put("alert_group", f"{group.fingerprint}:{group.incident_id}", {
            "fingerprint": group.fingerprint, "incident_id": group.incident_id, "count": group.count,
            "first_seen": group.first_seen.isoformat(), "last_seen": group.last_seen.isoformat()})

    def ingest(self, alerts: list[Alert]) -> None:
        """Process alerts in time order. If any alert belongs to another tenant, none is processed."""
        if any(a.tenant_id != self.ctx.tenant_id for a in alerts):
            raise ValueError("alert tenant_id does not match the caller's tenant")
        if self.store is None:
            self._ingest(alerts)
            return
        self._reload()
        before_groups = {(g.fingerprint, g.incident_id): (g.count, g.last_seen) for g in self.groups}
        before_volume, before_suppressed = self.volume, len(self.suppressed)
        self._ingest(alerts)
        for group in self.groups:
            if before_groups.get((group.fingerprint, group.incident_id)) != (group.count, group.last_seen):
                self._save_group(group)
        state = self.store.state_add_alert_counts(self.volume - before_volume,
                                                  len(self.suppressed) - before_suppressed)
        self.volume, self._suppressed_total = state.alert_volume, state.alert_suppressed

    def _ingest(self, alerts: list[Alert]) -> None:
        windows = self.change_windows.approved_windows(self.ctx)
        latest: dict[str, AlertGroup] = {}
        for group in self.groups:
            latest[group.fingerprint] = group
        for alert in sorted(alerts, key=lambda a: a.observed_at):
            self.volume += 1
            match = _covering_window(alert, windows)
            if match is not None:
                reason = f"change_window:{match.id}"
                self.suppressed.append(SuppressedAlert(alert, reason, match.id))
                self.audit.append(
                    "alert.suppressed",
                    "alert",
                    fingerprint(alert)[:16],
                    {
                        "rule_id": alert.rule_id,
                        "resource_id": alert.resource_id,
                        "reason": reason,
                    },
                )
                continue
            fp = fingerprint(alert)
            group = latest.get(fp)
            if group is not None and alert.observed_at - group.last_seen <= self.window:
                group.count += 1
                group.last_seen = max(group.last_seen, alert.observed_at)
                continue
            incident = self.incidents.create(
                alert.severity,
                alert.title or f"{alert.rule_id} on {alert.resource_id}",
                alert.resource_id,
                fp,
            )
            group = AlertGroup(fp, incident.id, 1, alert.observed_at, alert.observed_at)
            self.groups.append(group)
            latest[fp] = group

    def metrics(self) -> AlertZeroMetrics:
        # Interpretation of Property 39: suppressed alerts never reach grouping, so they are excluded from the
        # denominator. Equals 1 - incidents/alerts when nothing is suppressed. Spec owner to confirm (WS10 contract).
        if self.store is not None:
            self._reload()
        suppressed = self._suppressed_total if self.store is not None else len(self.suppressed)
        grouped = self.volume - suppressed
        ratio = None if grouped == 0 else 1 - len(self.groups) / grouped
        backlog = 0
        for group in self.groups:
            incident: Any = self.incidents.get(group.incident_id)
            state = getattr(incident, "state", None)
            if incident is not None and getattr(state, "value", state) == "open":
                backlog += 1
        return AlertZeroMetrics(
            volume=self.volume,
            deduplication_ratio=ratio,
            suppressed_count=suppressed,
            actionable_backlog=backlog,
        )


def _covering_window(alert: Alert, windows: list[ApprovedChangeWindow]) -> ApprovedChangeWindow | None:
    for window in windows:
        if window.start <= alert.observed_at <= window.end and alert.resource_id in window.resource_ids:
            return window
    return None
