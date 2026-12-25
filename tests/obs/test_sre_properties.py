from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

from dpe.notice import notice
from dpe.tenancy import Role, TenantContext
from dpe_obs.sre.persistent import RepositorySre
from dpe_obs.sre import (
    Alert,
    AlertCorrelator,
    ApprovedChangeWindow,
    OnCallSchedule,
    OnCallShift,
    RunbookAction,
    StandingApproval,
    StandingScope,
    TriageRecord,
    authorize_runbook_action,
    build_handover_content,
    compute_slo,
    resolve_oncall,
)

BASE = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
TENANT = "aaaaaaaa-0000-4000-8000-000000000001"
CTX = TenantContext(tenant_id=TENANT, user_id="u1", role=Role.builder)


def minutes(n: int) -> datetime:
    return BASE + timedelta(minutes=n)


# --- Property 38 -----------------------------------------------------------------------------------------------


@st.composite
def slo_inputs(draw):
    total = draw(st.integers(0, 5000))
    good = draw(st.integers(0, total))
    target = draw(st.integers(1, 9999)) / 10000
    threshold = (
        draw(st.sampled_from([0.5, 1.0, 2.0, 6.0, 14.4])) if draw(st.booleans()) else draw(st.integers(1, 200)) / 10
    )
    return target, good, total, threshold


@settings(max_examples=100, deadline=None)
@given(data=slo_inputs())
def test_property_38_slo_calculations(data):
    # Feature: dpe-multitenant-platform, Property 38: SLO calculations
    target, good, total, threshold = data
    status = compute_slo(target, good, total, threshold)
    if total == 0:
        assert status.status == "no_data" and status.alert is False
        assert status.attainment is None and status.burn_rate is None and status.error_budget_remaining is None
        return
    burn = (Fraction(total - good, total)) / (1 - Fraction(str(target)))  # observed error rate / allowed error rate
    assert status.status == "ok"
    assert status.attainment == good / total
    assert status.burn_rate == float(burn)
    assert 0.0 <= status.error_budget_remaining <= 1.0
    assert status.exhausted == (burn >= 1)
    if status.exhausted:
        assert status.error_budget_remaining == 0.0
    else:
        assert status.error_budget_remaining == float(1 - burn)
    assert status.alert == (burn > Fraction(str(threshold)))


# --- Property 39 -----------------------------------------------------------------------------------------------


class _Sink:
    """Records incidents. The incident store itself is another workstream's code."""

    def __init__(self):
        self.items = []

    def create(self, severity, title, resource_id=None, source_ref=None):
        item = SimpleNamespace(id=f"inc-{len(self.items)}", state="open", resource_id=resource_id)
        self.items.append(item)
        return item

    def get(self, incident_id):
        return next((i for i in self.items if i.id == incident_id), None)

    def list(self, state=None):
        return list(self.items)


class _Audit:
    def __init__(self):
        self.events = []

    def append(self, action, resource_type, resource_id, metadata):
        self.events.append((action, metadata))


class _Windows:
    def __init__(self, windows):
        self.windows = windows

    def approved_windows(self, ctx):
        return list(self.windows)


RESOURCES = ["r1", "r2", "r3"]


@st.composite
def alert_streams(draw):
    alerts = [
        Alert(
            tenant_id=TENANT,
            rule_id=draw(st.sampled_from(["lag", "down"])),
            resource_id=draw(st.sampled_from(RESOURCES)),
            symptom_key=draw(st.sampled_from(["", "s"])),
            observed_at=minutes(draw(st.integers(0, 240))),
        )
        for _ in range(draw(st.integers(0, 40)))
    ]
    windows = []
    for index in range(draw(st.integers(0, 3))):
        start = draw(st.integers(0, 240))
        windows.append(
            ApprovedChangeWindow(
                id=f"cw-{index}",
                start=minutes(start),
                end=minutes(start + draw(st.integers(0, 60))),
                resource_ids=draw(st.lists(st.sampled_from(RESOURCES), max_size=3)),
            )
        )
    return alerts, windows, draw(st.integers(1, 30))


@settings(max_examples=100, deadline=None)
@given(data=alert_streams())
def test_property_39_alert_grouping_conserves_alerts(data):
    # Feature: dpe-multitenant-platform, Property 39: Alert grouping conserves alerts
    alerts, windows, window_minutes = data
    sink, audit = _Sink(), _Audit()
    correlator = AlertCorrelator(CTX, sink, _Windows(windows), audit, timedelta(minutes=window_minutes))
    correlator.ingest(alerts)

    def covered(alert):
        return any(w.start <= alert.observed_at <= w.end and alert.resource_id in w.resource_ids for w in windows)

    expected_suppressed = [a for a in alerts if covered(a)]
    grouped = [a for a in alerts if not covered(a)]
    assert len(correlator.suppressed) == len(expected_suppressed)
    assert all(s.reason and covered(s.alert) for s in correlator.suppressed)
    assert len(audit.events) == len(correlator.suppressed)
    # Reference grouping: per fingerprint, a new group starts after a gap larger than the window.
    by_fp = {}
    for alert in grouped:
        by_fp.setdefault((alert.rule_id, alert.resource_id, alert.symptom_key), []).append(alert.observed_at)
    expected_counts = []
    for times in by_fp.values():
        times.sort()
        run = 1
        for previous, current in zip(times, times[1:]):
            if current - previous > timedelta(minutes=window_minutes):
                expected_counts.append(run)
                run = 1
            else:
                run += 1
        expected_counts.append(run)
    assert sorted(g.count for g in correlator.groups) == sorted(expected_counts)
    assert len(sink.items) == len(correlator.groups)  # exactly one Incident per group
    assert sum(g.count for g in correlator.groups) + len(correlator.suppressed) == len(alerts)
    metrics = correlator.metrics()
    assert metrics.volume == len(alerts) and metrics.suppressed_count == len(expected_suppressed)
    if grouped:
        assert metrics.deduplication_ratio == 1 - len(correlator.groups) / len(grouped)
    else:
        assert metrics.deduplication_ratio is None


# --- Property 40 -----------------------------------------------------------------------------------------------

ENVS, TYPES, BOOKS = ["dev", "stage", "prod"], ["kafka", "db"], ["lag-high", "job-failures"]
RISKS = ["low", "medium", "high"]


@st.composite
def approvals_and_actions(draw):
    approvals = [
        StandingApproval(
            id=f"sa-{index}",
            scope=StandingScope(
                environment_ids=draw(st.lists(st.sampled_from(ENVS), max_size=3)),
                resource_types=draw(st.lists(st.sampled_from(TYPES), max_size=2)),
                runbook_ids=draw(st.lists(st.sampled_from(BOOKS), max_size=2)),
            ),
            risk_ceiling=draw(st.sampled_from(RISKS)),
            expires_at=minutes(draw(st.integers(-60, 60))),
            max_uses=draw(st.integers(1, 3)),
            uses=draw(st.integers(0, 4)),
        )
        for index in range(draw(st.integers(0, 5)))
    ]
    action = RunbookAction(
        environment_id=draw(st.sampled_from(ENVS)),
        resource_type=draw(st.sampled_from(TYPES)),
        runbook_id=draw(st.sampled_from(BOOKS)),
        risk=draw(st.sampled_from(RISKS)),
    )
    return approvals, action, draw(st.booleans())


@settings(max_examples=100, deadline=None)
@given(data=approvals_and_actions())
def test_property_40_standing_approval_scope(data):
    # Feature: dpe-multitenant-platform, Property 40: Standing approval scope
    approvals, action, allows = data
    now = BASE
    order = {"low": 0, "medium": 1, "high": 2}

    def covers(a):
        return (
            action.environment_id in a.scope.environment_ids
            and action.resource_type in a.scope.resource_types
            and action.runbook_id in a.scope.runbook_ids
            and a.expires_at > now
            and a.uses < a.max_uses
            and order[a.risk_ceiling] >= order[action.risk]
        )

    executed, approval_id, reason = authorize_runbook_action(action, approvals, allows, now)
    covering = [a.id for a in approvals if covers(a)]
    assert executed == (allows and bool(covering))
    if executed:
        assert approval_id in covering
    else:
        assert approval_id is None and reason


# Property 40 on the persistent store: the scope check and the use count hold when approvals are read from and spent in
# the repository (in memory and, when DPE_TEST_DATABASE_URL is set, PostgreSQL), also under concurrent use.
_PG: dict = {}
def _stores():
    """Fresh tenant on each available backend: ``(repository, ctx)`` pairs."""
    from dpe_store import InMemoryRepository
    repos = [InMemoryRepository()]
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if url:
        if "repo" not in _PG:
            from dpe_store.migrate import upgrade
            from dpe_store.postgres import PostgresRepository
            upgrade(url)
            _PG["repo"] = PostgresRepository(url)
        repos.append(_PG["repo"])
    out = []
    for repo in repos:
        tenant = repo.platform.tenants.create("p40")
        out.append((repo, TenantContext(tenant_id=tenant.id, user_id="u1", role=Role.admin)))
    return out
@st.composite
def stored_approvals_and_action(draw):
    approvals = [
        dict(
            scope=StandingScope(
                environment_ids=draw(st.lists(st.sampled_from(ENVS), max_size=3)),
                resource_types=draw(st.lists(st.sampled_from(TYPES), max_size=2)),
                runbook_ids=draw(st.lists(st.sampled_from(BOOKS), max_size=2)),
            ),
            risk_ceiling=draw(st.sampled_from(RISKS)),
            expires_at=minutes(draw(st.integers(-60, 60))),
            max_uses=draw(st.integers(1, 3)),
        )
        for _ in range(draw(st.integers(0, 4)))
    ]
    action = RunbookAction(
        environment_id=draw(st.sampled_from(ENVS)),
        resource_type=draw(st.sampled_from(TYPES)),
        runbook_id=draw(st.sampled_from(BOOKS)),
        risk=draw(st.sampled_from(RISKS)),
    )
    return approvals, action, draw(st.integers(1, 8))
@settings(max_examples=100, deadline=None)
@given(data=stored_approvals_and_action())
def test_property_40_standing_approval_scope_on_the_persistent_store(data):
    # Feature: dpe-multitenant-platform, Property 40: Standing approval scope
    specs, action, attempts = data
    order = {"low": 0, "medium": 1, "high": 2}
    for repo, ctx in _stores():
        sre = RepositorySre(repo).for_tenant(ctx)
        ids = [sre.standing_approvals.create(StandingApproval(created_by="u1", **spec)).id for spec in specs]
        spent: dict[str, int] = {i: 0 for i in ids}
        for _ in range(attempts):
            decision = authorize_runbook_action(action, sre.standing_approvals.list(), True, BASE)
            if not decision.executed:
                break
            chosen = sre.standing_approvals.get(decision.approval_id)
            spec = specs[ids.index(decision.approval_id)]
            assert action.environment_id in chosen.scope.environment_ids and spec["expires_at"] > BASE
            assert order[chosen.risk_ceiling] >= order[action.risk]
            consumed = sre.standing_approvals.consume(decision.approval_id, BASE)
            assert consumed is not None and consumed.uses == spent[decision.approval_id] + 1
            spent[decision.approval_id] += 1
        for approval_id, count in spent.items():
            stored = sre.standing_approvals.get(approval_id)
            assert stored.uses == count <= stored.max_uses
        for approval_id, spec in zip(ids, specs):  # an expired or used-up approval can never be spent
            if spec["expires_at"] <= BASE or spent[approval_id] >= spec["max_uses"]:
                assert sre.standing_approvals.consume(approval_id, BASE) is None
@settings(max_examples=100, deadline=None)
@given(max_uses=st.integers(1, 4), threads=st.integers(2, 8))
def test_property_40_concurrent_use_never_exceeds_max_uses(max_uses, threads):
    # Feature: dpe-multitenant-platform, Property 40: Standing approval scope
    for repo, ctx in _stores():
        approvals = RepositorySre(repo).for_tenant(ctx).standing_approvals
        approval = approvals.create(StandingApproval(
            scope=StandingScope(environment_ids=["dev"], resource_types=["kafka"], runbook_ids=["lag-high"]),
            expires_at=minutes(30), max_uses=max_uses, created_by="u1"))
        gate, results = threading.Barrier(threads), []
        def spend():
            gate.wait()
            results.append(approvals.consume(approval.id, BASE))
        workers = [threading.Thread(target=spend) for _ in range(threads)]
        [w.start() for w in workers]
        [w.join() for w in workers]
        assert sum(r is not None for r in results) == min(max_uses, threads)
        assert approvals.get(approval.id).uses == min(max_uses, threads)
        assert approvals.consume(approval.id, minutes(31)) is None  # after expiry nothing is spent
# --- Property 41 -----------------------------------------------------------------------------------------------


@st.composite
def shifts_and_incidents(draw):
    start = draw(st.integers(0, 600))
    end = start + draw(st.integers(1, 600))
    ids = draw(st.lists(st.integers(0, 10_000), unique=True, max_size=12))
    triage = [
        TriageRecord(
            id=f"i{n}",
            triaged_at=minutes(draw(st.integers(-100, 1300))),
            actions=[f"action for i{n}" for _ in range(draw(st.integers(0, 2)))],
            pending_decisions=[f"decision for i{n}" for _ in range(draw(st.integers(0, 2)))],
        )
        for n in ids
    ]
    extra = draw(st.lists(st.integers(10_001, 20_000), unique=True, max_size=4))  # incidents never triaged
    incidents = [
        SimpleNamespace(
            id=f"i{n}",
            state=draw(st.sampled_from(["open", "acknowledged", "resolved"])),
            created_at=minutes(draw(st.integers(-100, 1300))),
        )
        for n in [*ids, *extra]
    ]
    return minutes(start), minutes(end), triage, incidents


@settings(max_examples=100, deadline=None)
@given(data=shifts_and_incidents())
def test_property_41_handover_report_completeness(data):
    # Feature: dpe-multitenant-platform, Property 41: Handover report completeness
    start, end, triage, incidents = data
    content = build_handover_content(start, end, triage, incidents)
    handled = {t.id for t in triage if start <= t.triaged_at < end}
    assert set(content.incidents_handled) == handled and len(content.incidents_handled) == len(handled)
    in_period_actions = [a for t in triage if t.id in handled for a in t.actions]
    in_period_pending = [d for t in triage if t.id in handled for d in t.pending_decisions]
    assert sorted(content.actions_taken) == sorted(in_period_actions)
    assert sorted(content.pending_decisions) == sorted(in_period_pending)
    expected_open = {
        i.id for i in incidents if i.state != "resolved" and (i.id in handled or start <= i.created_at < end)
    }
    assert set(content.open_incidents) == expected_open and len(content.open_incidents) == len(expected_open)
    outside = {t.id for t in triage if t.id not in handled}
    for n in outside:
        assert n not in content.incidents_handled
        assert f"action for {n}" not in content.actions_taken and f"decision for {n}" not in content.pending_decisions
    assert content.notice == notice()


# --- Property 42 -----------------------------------------------------------------------------------------------

USERS = ["ann", "bob", "cy", "dee", "eve", "fay"]


@st.composite
def schedules(draw):
    rotation = []
    for _ in range(draw(st.integers(0, 6))):
        start = draw(st.integers(0, 100))
        rotation.append(
            OnCallShift(
                user_id=draw(st.sampled_from(USERS)),
                start=minutes(start),
                end=minutes(start + draw(st.integers(1, 60))),
            )
        )
    escalation = draw(st.lists(st.sampled_from(USERS), max_size=4))
    return OnCallSchedule(id="s", rotation=rotation, escalation=escalation), minutes(draw(st.integers(-10, 170)))


@settings(max_examples=100, deadline=None)
@given(data=schedules())
def test_property_42_on_call_resolution(data):
    # Feature: dpe-multitenant-platform, Property 42: On-call resolution
    schedule, t = data
    result = resolve_oncall(schedule, t)
    covering = [s for s in schedule.rotation if s.start <= t < s.end]
    configured = set(schedule.escalation) | {s.user_id for s in schedule.rotation}
    if covering:
        latest = max(s.start for s in covering)
        assert result.primary == min(s.user_id for s in covering if s.start == latest)
        assert result.primary in {s.user_id for s in covering}
    else:
        assert result.primary is None
    assert result.primary not in result.escalation
    assert len(result.escalation) == len(set(result.escalation))
    assert set(result.escalation) == configured - {result.primary}
    configured_first = [u for u in dict.fromkeys(schedule.escalation) if u != result.primary]
    assert result.escalation[: len(configured_first)] == configured_first
    reordered = schedule.model_copy(update={"rotation": list(reversed(schedule.rotation))})
    assert resolve_oncall(reordered, t).primary == result.primary
