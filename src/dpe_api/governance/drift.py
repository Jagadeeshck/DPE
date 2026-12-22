"""Scheduled drift detection. It only reads: a refresh-only plan, a finding, and for production an incident.

Nothing here creates an apply or destroy run (drift never applies, security-and-secrets.md).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from dpe.secrets import Redactor
from dpe_store.models import DriftFindingRecord, Environment, EnvironmentType, IncidentState

# Cron subset ----------------------------------------------------------------------------------------------
# Five fields: minute hour day-of-month month day-of-week (0 = Sunday). Items: *, */n, a, a-b, joined by commas.
_FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("day of month", 1, 31), ("month", 1, 12), ("day of week", 0, 6))


def _parse_field(text: str, name: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for item in text.split(","):
        if item == "*":
            values.update(range(low, high + 1))
        elif item.startswith("*/"):
            step = item[2:]
            if not step.isdigit() or int(step) < 1:
                raise ValueError(f"invalid step in cron {name} field: {item!r}")
            values.update(range(low, high + 1, int(step)))
        elif item.isdigit():
            values.add(_bounded(int(item), name, low, high))
        elif item.count("-") == 1 and all(part.isdigit() for part in item.split("-")):
            start, end = (int(part) for part in item.split("-"))
            if start > end:
                raise ValueError(f"invalid range in cron {name} field: {item!r}")
            values.update(range(_bounded(start, name, low, high), _bounded(end, name, low, high) + 1))
        else:
            raise ValueError(f"unsupported cron {name} field: {item!r}")
    return frozenset(values)


def _bounded(value: int, name: str, low: int, high: int) -> int:
    if name == "day of week" and value == 7:
        return 0
    if not low <= value <= high:
        raise ValueError(f"cron {name} value {value} is outside {low}-{high}")
    return value


def _parse(expr: str) -> tuple[frozenset[int], ...]:
    parts = expr.split() if isinstance(expr, str) else []
    if len(parts) != 5:
        raise ValueError("a cron expression has five fields: minute hour day-of-month month day-of-week")
    return tuple(_parse_field(part, name, low, high) for part, (name, low, high) in zip(parts, _FIELDS))


def validate_cron(expr: str) -> None:
    """Raise ``ValueError`` when ``expr`` is not in the supported cron subset."""
    _parse(expr)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _day_matches(fields: tuple[frozenset[int], ...], moment: datetime, dom_star: bool, dow_star: bool) -> bool:
    dom_ok = moment.day in fields[2]
    dow_ok = (moment.isoweekday() % 7) in fields[4]
    if dom_star or dow_star:  # standard cron: both restricted means either may match
        return dom_ok and dow_ok
    return dom_ok or dow_ok


def next_after(expr: str, after: datetime) -> datetime | None:
    """The first scheduled minute strictly after ``after`` (UTC), or None when none exists within five years."""
    fields = _parse(expr)
    parts = expr.split()
    dom_star, dow_star = parts[2].startswith("*"), parts[4].startswith("*")
    moment = _utc(after).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = moment + timedelta(days=366 * 5)
    while moment <= limit:
        if moment.month not in fields[3]:
            moment = (moment.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
        elif not _day_matches(fields, moment, dom_star, dow_star):
            moment = moment.replace(hour=0, minute=0) + timedelta(days=1)
        elif moment.hour not in fields[1]:
            moment = moment.replace(minute=0) + timedelta(hours=1)
        elif moment.minute not in fields[0]:
            moment += timedelta(minutes=1)
        else:
            return moment
    return None


def due(expr: str, last_run: datetime | None, now: datetime) -> bool:
    """True when a scheduled time lies in ``(last_run, now]``. Without a previous run the check is due."""
    validate_cron(expr)
    if last_run is None:
        return True
    scheduled = next_after(expr, last_run)
    return scheduled is not None and scheduled <= _utc(now)


# Drift detection -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DriftResult:
    has_diff: bool
    summary: dict[str, Any] = field(default_factory=dict)


class DriftRunner(Protocol):
    """The only operation drift detection may use: a refresh-only plan. There is no apply or destroy here."""

    def refresh_only_plan(self, environment: Environment) -> DriftResult: ...


CHECKED_ACTION = "drift.checked"


class DriftService:
    def __init__(self, clock: Any = None, redactor: Redactor | None = None) -> None:
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.redactor = redactor or Redactor()

    def run_for_environment(
        self, tenant_repo: Any, environment: Environment, runner: DriftRunner, notifier: Any = None
    ) -> DriftFindingRecord | None:
        """One refresh-only check. A non-empty diff records a redacted finding.

        Production also opens one high Incident, and reuses it while it stays open so persistent drift does not
        open a new Incident on every check.
        """
        now = _utc(self.clock())
        try:
            result = runner.refresh_only_plan(environment)
        except Exception as exc:  # the runner is external code; a failed check is audited and retried next tick
            tenant_repo.audit.append(
                "drift.check_failed",
                "environment",
                environment.id,
                {"checked_at": now.isoformat(), "error_type": type(exc).__name__},
            )
            return None
        tenant_repo.audit.append(
            CHECKED_ACTION,
            "environment",
            environment.id,
            {"checked_at": now.isoformat(), "has_diff": bool(result.has_diff)},
        )
        if not result.has_diff:
            return None
        finding = tenant_repo.drift_findings.create(environment.id, self.redactor.redact_mapping(dict(result.summary)))
        if finding is None:
            return None
        if environment.type == EnvironmentType.production:
            incident = self._open_incident(tenant_repo, environment) or tenant_repo.incidents.create(
                "high",
                f"Configuration drift detected in {environment.name}",
                resource_id=environment.id,
                source_ref=f"drift:{finding.id}",
            )
            self._notify(tenant_repo, notifier, "drift.detected", environment, finding.id, incident.id)
        return finding

    def run_due(self, tenant_repo: Any, runner: DriftRunner, notifier: Any = None) -> list[DriftFindingRecord]:
        """Check every environment whose resolved profile has a drift schedule that is due now."""
        from dpe_api.governance.profiles import resolve_profile  # local: profiles imports this module
        from dpe_api.governance.service import profile_from_record

        now = _utc(self.clock())
        tenant_default = profile_from_record(tenant_repo.governance_profiles.get(None))
        findings: list[DriftFindingRecord] = []
        for environment in tenant_repo.environments.list():
            profile = resolve_profile(
                environment.type,
                profile_from_record(tenant_repo.governance_profiles.get(environment.id)),
                tenant_default,
            )
            if not profile.drift_schedule:
                continue
            try:
                is_due = due(profile.drift_schedule, self._last_checked(tenant_repo, environment.id), now)
            except ValueError:
                continue  # a stored invalid schedule never runs
            if is_due:
                finding = self.run_for_environment(tenant_repo, environment, runner, notifier)
                if finding is not None:
                    findings.append(finding)
        return findings

    @staticmethod
    def _open_incident(tenant_repo: Any, environment: Environment) -> Any | None:
        for state in (IncidentState.open, IncidentState.acknowledged):
            for incident in tenant_repo.incidents.list(state):
                if incident.resource_id == environment.id and (incident.source_ref or "").startswith("drift:"):
                    return incident
        return None

    @staticmethod
    def _last_checked(tenant_repo: Any, environment_id: str) -> datetime | None:
        checked = [
            datetime.fromisoformat(e.metadata["checked_at"])
            for e in tenant_repo.audit.list("environment", environment_id)
            if e.action == CHECKED_ACTION and e.metadata.get("checked_at")  # a failed check is retried next tick
        ]
        return max(checked) if checked else None

    @staticmethod
    def _notify(
        tenant_repo: Any, notifier: Any, event: str, environment: Environment, finding_id: str, incident_id: str
    ) -> None:
        if notifier is None:
            return
        payload = {
            "tenant_id": environment.tenant_id,
            "environment_id": environment.id,
            "finding_id": finding_id,
            "incident_id": incident_id,
        }
        try:
            notifier.notify(event, payload)
        except Exception:  # a channel outage must not undo the finding
            tenant_repo.audit.append("notification.failed", "environment", environment.id, {"event": event})
