from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone

import pytest

from dpe.notice import notice
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.registry import AgentRegistry
from dpe_agents.service import AgentService
from dpe_obs import ElasticsearchGateway
from dpe_obs.models import TimeRange
from dpe_obs.sre import (
    Alert,
    AlertCorrelator,
    AlertRuleSpec,
    AnomalyJobSpec,
    ApprovedChangeWindow,
    CaseSpec,
    InMemorySreRepository,
    NightShiftConfig,
    NightShiftScheduler,
    OnCallSchedule,
    OnCallShift,
    ResourceInfo,
    RunbookCatalog,
    Slo,
    SloMonitor,
    SreManager,
    StandingApproval,
    StandingApprovalProhibited,
    StandingApprovalRequest,
    StandingScope,
    TriageRecord,
    compute_slo,
    create_standing_approval,
    resolve_oncall,
)
from dpe_obs.version import evaluate_versions
from dpe_store import InMemoryRepository

NIGHT = datetime(2025, 1, 1, 3, 0, tzinfo=timezone.utc)  # Wednesday 03:00 UTC
DAY = datetime(2025, 1, 1, 11, 0, tzinfo=timezone.utc)
OK_VERSION = evaluate_versions("9.6.0", "9.6.1")
OLD_VERSION = evaluate_versions("9.5.2", "9.6.0")
TENANT_A = "aaaaaaaa-0000-4000-8000-000000000001"
TENANT_B = "bbbbbbbb-0000-4000-8000-000000000002"


def ctx(tenant=TENANT_A, role=Role.builder, status=TenantStatus.active, user="u1"):
    return TenantContext(tenant_id=tenant, user_id=user, role=role, tenant_status=status)


# --- fakes (external systems only) ------------------------------------------------------------------------------


class FakeKibana:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def _record(self, name, space, ident, body):
        if self.fail:
            raise RuntimeError("kibana down password=hunter2 api_key=abc123SECRET")
        self.calls.append((name, space, ident, body))
        return {"ok": True}

    def put_alert_rule(self, space_id, rule_id, body):
        return self._record("rule", space_id, rule_id, body)

    def put_ml_job(self, space_id, job_id, body):
        return self._record("ml", space_id, job_id, body)

    def put_slo(self, space_id, slo_id, body):
        return self._record("slo", space_id, slo_id, body)
    def delete_alert_rule(self, space_id, rule_id):
        return self._record("rule-delete", space_id, rule_id, None)
    def delete_ml_job(self, space_id, job_id):
        return self._record("ml-delete", space_id, job_id, None)
    def delete_slo(self, space_id, slo_id):
        return self._record("slo-delete", space_id, slo_id, None)

    def create_case(self, space_id, body):
        return self._record("case", space_id, None, body)


class FakeWorkerQueue:
    def __init__(self, fail=False):
        self.jobs, self.fail = [], fail

    def enqueue_runbook(self, ctx, job):
        if self.fail:
            raise RuntimeError("queue down password=hunter2 api_key=abc123SECRET")
        self.jobs.append((ctx, job))
        return f"job-{len(self.jobs)}"


class FakeNotifier:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def notify(self, ctx, user_id, subject, body):
        if self.fail:
            raise RuntimeError("smtp down password=hunter2 api_key=abc123SECRET")
        self.sent.append((user_id, subject, body))


class FakeProfiles:
    def __init__(self, allowed=()):
        self.allowed = set(allowed)

    def allows_standing_approvals(self, ctx, environment_id):
        return environment_id in self.allowed


class FakeLocator:
    def __init__(self, mapping):
        self.mapping = mapping

    def locate(self, ctx, resource_id):
        return self.mapping.get(resource_id)


class FakeWindows:
    def __init__(self, windows=()):
        self.windows = list(windows)

    def approved_windows(self, ctx):
        return list(self.windows)


class FakeES:
    def __init__(self, hits=None):
        self.hits = hits or []

    def search(self, *, index, body, request_timeout):
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}


def manager(status=OK_VERSION, client=None):
    client = client or FakeKibana()
    return SreManager(client, lambda: status), client


# --- version gate and management bodies -------------------------------------------------------------------------


def _all_manager_calls(mgr, c):
    return [
        mgr.upsert_alert_rule(c, AlertRuleSpec(id="lag", name="Lag", metric="kafka.consumer.lag", threshold=10)),
        mgr.create_anomaly_job(c, AnomalyJobSpec(id="lag-anomaly", metric="kafka.consumer.lag")),
        mgr.upsert_slo(c, Slo(id="orders", resource_id="r1", target=0.99, window="30d", indicator="availability")),
        mgr.open_case(c, CaseSpec(title="Lag incident")),
    ]


@pytest.mark.parametrize("status", [OLD_VERSION, evaluate_versions(None, None)])
def test_version_gate_disables_every_sre_feature_without_calling_the_client(status):
    mgr, client = manager(status)
    results = _all_manager_calls(mgr, ctx())
    assert [r.observability_status for r in results] == ["unsupported_version"] * 4
    assert all(r.data is None for r in results)
    assert client.calls == []


def test_a_single_disabled_feature_only_disables_that_feature():
    status = OK_VERSION.model_copy(update={"disabled_features": ["ml"]})
    mgr, client = manager(status)
    rule, job, slo, case = _all_manager_calls(mgr, ctx())
    assert [rule.observability_status, job.observability_status, slo.observability_status] == [
        "ok",
        "unsupported_version",
        "ok",
    ]
    assert case.observability_status == "ok"
    assert [c[0] for c in client.calls] == ["rule", "slo", "rule", "case"]


def test_every_body_carries_tenant_filter_index_space_and_prefixed_ids():
    mgr, client = manager()
    results = _all_manager_calls(mgr, ctx())
    assert all(r.observability_status == "ok" for r in results)
    assert [c[0] for c in client.calls] == ["rule", "ml", "slo", "rule", "case"]
    for name, space, ident, body in client.calls:
        text = json.dumps(body)
        assert space == f"dpe-{TENANT_A}"
        assert TENANT_B not in text
        # the burn-rate rule has no query of its own: it points at the tenant's SLO (whose indicator carries the
        # tenant filter and index) inside the tenant's space, and Kibana's rule schema has no place for a filter
        burn_rule = name == "rule" and "slo-burn" in ident
        assert f'"dpe.tenant": "{TENANT_A}"' in text or name == "case" or burn_rule
        if name != "case" and not burn_rule:
            assert f"dataobs-{TENANT_A}-" in text
            if name == "slo":  # Kibana accepts 8 to 36 characters; a tenant UUID plus id is longer, so it is hashed
                assert ident == SreManager._kibana_slo_id(f"{TENANT_A}-orders") and len(ident) <= 36
            else:
                assert ident.startswith(f"{TENANT_A}-")
        else:
            assert TENANT_A in body["tags"]
    assert results[2].data["id"] == f"{TENANT_A}-orders"
    assert client.calls[3][2] == f"{TENANT_A}-slo-burn-orders"


def test_deletes_go_to_the_tenant_space_with_the_same_scoped_ids():
    mgr, client = manager()
    results = [mgr.delete_alert_rule(ctx(), "lag"), mgr.delete_anomaly_job(ctx(), "lag-anomaly"),
               mgr.delete_slo(ctx(), "orders")]
    assert all(r.observability_status == "ok" for r in results)
    assert [(c[0], c[1]) for c in client.calls] == [("rule-delete", f"dpe-{TENANT_A}"), ("ml-delete", f"dpe-{TENANT_A}"),
                                                    ("rule-delete", f"dpe-{TENANT_A}"), ("slo-delete", f"dpe-{TENANT_A}")]
    assert client.calls[0][2] == f"{TENANT_A}-lag" and client.calls[1][2] == f"{TENANT_A}-lag-anomaly"
    assert client.calls[2][2] == f"{TENANT_A}-slo-burn-orders"
    assert client.calls[3][2] == SreManager._kibana_slo_id(f"{TENANT_A}-orders")
    assert manager(OLD_VERSION)[0].delete_slo(ctx(), "orders").observability_status == "unsupported_version"
def test_invalid_ids_are_rejected_and_backend_failures_degrade_without_raising():
    mgr, client = manager()
    with pytest.raises(ValueError):
        mgr.upsert_alert_rule(ctx(), AlertRuleSpec(id="a/../b", name="x", metric="m", threshold=1))
    failing, _ = manager(client=FakeKibana(fail=True))
    result = failing.open_case(ctx(), CaseSpec(title="t"))
    assert result.observability_status == "degraded" and result.data is None


def test_suspended_tenant_and_viewer_cannot_change_observability_settings():
    mgr, client = manager()
    spec = CaseSpec(title="t")
    with pytest.raises(PermissionError):
        mgr.open_case(ctx(status=TenantStatus.suspended), spec)
    with pytest.raises(PermissionError):
        mgr.open_case(ctx(role=Role.viewer), spec)
    assert client.calls == []


# --- tenant-bound repository ------------------------------------------------------------------------------------


def _approval(**changes):
    base = dict(
        scope=StandingScope(environment_ids=["dev"], resource_types=["kafka"], runbook_ids=["lag-high"]),
        expires_at=NIGHT + timedelta(days=1),
        max_uses=2,
    )
    base.update(changes)
    return StandingApproval(**base)


def test_cross_tenant_get_update_delete_return_none():
    repo = InMemorySreRepository()
    a, b = repo.for_tenant(ctx(TENANT_A)), repo.for_tenant(ctx(TENANT_B))
    stored = a.standing_approvals.create(_approval())
    assert stored.tenant_id == TENANT_A
    assert b.standing_approvals.get(stored.id) is None
    assert b.standing_approvals.update(stored.id, max_uses=9) is None
    assert b.standing_approvals.delete(stored.id) is False
    assert b.standing_approvals.consume(stored.id, NIGHT) is None
    assert b.standing_approvals.list() == []
    assert a.standing_approvals.get(stored.id).max_uses == 2


def test_mismatched_tenant_id_is_rejected_and_ids_cannot_be_changed():
    repo = InMemorySreRepository()
    view = repo.for_tenant(ctx(TENANT_A))
    with pytest.raises(PermissionError):
        view.standing_approvals.create(_approval(tenant_id=TENANT_B))
    stored = view.standing_approvals.create(_approval())
    with pytest.raises(ValueError):
        view.standing_approvals.update(stored.id, tenant_id=TENANT_B)


def test_suspended_tenant_cannot_write_but_can_read():
    repo = InMemorySreRepository()
    stored = repo.for_tenant(ctx()).standing_approvals.create(_approval())
    frozen = repo.for_tenant(ctx(status=TenantStatus.suspended))
    assert frozen.standing_approvals.get(stored.id) is not None
    with pytest.raises(PermissionError):
        frozen.standing_approvals.create(_approval())
    with pytest.raises(PermissionError):
        frozen.standing_approvals.update(stored.id, max_uses=5)
    with pytest.raises(PermissionError):
        frozen.standing_approvals.delete(stored.id)
    with pytest.raises(PermissionError):
        frozen.standing_approvals.consume(stored.id, NIGHT)
    with pytest.raises(PermissionError):
        frozen.oncall_schedules.create(OnCallSchedule())


def test_consume_is_atomic_and_never_exceeds_max_uses_or_expiry():
    repo = InMemorySreRepository()
    view = repo.for_tenant(ctx())
    stored = view.standing_approvals.create(_approval(max_uses=5))
    wins = []

    def worker():
        if view.standing_approvals.consume(stored.id, NIGHT) is not None:
            wins.append(1)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wins) == 5 and view.standing_approvals.get(stored.id).uses == 5
    assert view.standing_approvals.consume(stored.id, NIGHT) is None
    expired = view.standing_approvals.create(_approval(expires_at=NIGHT))
    assert view.standing_approvals.consume(expired.id, NIGHT) is None


# --- standing approvals ----------------------------------------------------------------------------------------


def _request(**changes):
    base = dict(
        scope=StandingScope(environment_ids=["dev"], resource_types=["kafka"], runbook_ids=["lag-high"]),
        expires_at=NIGHT + timedelta(days=1),
        max_uses=3,
    )
    base.update(changes)
    return StandingApprovalRequest(**base)


class _Audit:
    def __init__(self):
        self.events = []

    def append(self, action, resource_type, resource_id, metadata):
        self.events.append((action, resource_type, resource_id, metadata))


def test_production_standing_approval_is_refused_with_code_and_creates_nothing():
    repo = InMemorySreRepository()
    view, audit = repo.for_tenant(ctx(role=Role.approver)), _Audit()
    request = _request(scope=StandingScope(environment_ids=["production"], resource_types=["k"], runbook_ids=["r"]))
    with pytest.raises(StandingApprovalProhibited) as err:
        create_standing_approval(
            ctx(role=Role.approver), request, FakeProfiles({"dev"}), view.standing_approvals, audit, NIGHT
        )
    assert err.value.code == "standing_approval_prohibited"
    assert view.standing_approvals.list() == [] and audit.events == []


@pytest.mark.parametrize(
    "role,status,changes,error",
    [
        (Role.builder, TenantStatus.active, {}, PermissionError),
        (Role.viewer, TenantStatus.active, {}, PermissionError),
        (Role.admin, TenantStatus.suspended, {}, PermissionError),
        (Role.admin, TenantStatus.active, {"risk_ceiling": "medium"}, ValueError),
        (Role.admin, TenantStatus.active, {"max_uses": 0}, ValueError),
        (Role.admin, TenantStatus.active, {"expires_at": NIGHT}, ValueError),
        (Role.admin, TenantStatus.active, {"scope": StandingScope(environment_ids=["dev"])}, ValueError),
    ],
)
def test_invalid_standing_approval_requests_are_refused(role, status, changes, error):
    repo = InMemorySreRepository()
    c = ctx(role=role, status=status)
    with pytest.raises(error):
        create_standing_approval(
            c, _request(**changes), FakeProfiles({"dev"}), repo.for_tenant(c).standing_approvals, _Audit(), NIGHT
        )


def test_standing_approval_is_created_and_audited():
    repo = InMemorySreRepository()
    c, audit = ctx(role=Role.approver, user="boss"), _Audit()
    approval = create_standing_approval(
        c, _request(), FakeProfiles({"dev"}), repo.for_tenant(c).standing_approvals, audit, NIGHT
    )
    assert approval.created_by == "boss" and approval.tenant_id == TENANT_A and approval.uses == 0
    assert audit.events[0][0] == "standing_approval.created" and audit.events[0][2] == approval.id


# --- SLO and alert grouping -------------------------------------------------------------------------------------


def test_compute_slo_examples():
    status = compute_slo(0.99, good=990, total=1000, burn_threshold=2.0)
    assert status.attainment == pytest.approx(0.99)
    assert status.burn_rate == pytest.approx(1.0) and status.exhausted and not status.alert
    assert status.error_budget_remaining == 0
    assert compute_slo(0.99, 0, 0, 1.0).status == "no_data"
    assert compute_slo(0.99, 0, 0, 1.0).alert is False


def test_slo_monitor_turns_a_breach_into_an_alert_and_ignores_no_data():
    gateway_ok = ElasticsearchGateway(
        FakeES([{"dpe.tenant": TENANT_A, "slo.id": "orders", "slo.good": 90, "slo.total": 100}]),
        lambda: OK_VERSION,
    )
    slo = Slo(id="orders", resource_id="r1", target=0.99, window="7d", indicator="availability")
    alerts = SloMonitor().check(ctx(), [slo], gateway_ok, NIGHT)
    assert [a.rule_id for a in alerts] == ["slo-burn:orders"] and alerts[0].tenant_id == TENANT_A
    empty = ElasticsearchGateway(FakeES([]), lambda: OK_VERSION)
    assert SloMonitor().check(ctx(), [slo], empty, NIGHT) == []
    old = ElasticsearchGateway(FakeES([]), lambda: OLD_VERSION)
    assert SloMonitor().check(ctx(), [slo], old, NIGHT) == []
    assert TimeRange(start=NIGHT - timedelta(days=7), end=NIGHT)


def _alert(rule="lag", resource="r1", at=NIGHT, tenant=TENANT_A, symptom="s"):
    return Alert(tenant_id=tenant, rule_id=rule, resource_id=resource, symptom_key=symptom, observed_at=at)


def _incident_repo():
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("acme")
    c = TenantContext(tenant.id, "u1", Role.builder)
    return repo, c, repo.for_tenant(c)


def test_alert_from_another_tenant_is_rejected_and_nothing_is_processed():
    _, c, view = _incident_repo()
    correlator = AlertCorrelator(c, view.incidents, FakeWindows(), view.audit)
    with pytest.raises(ValueError):
        correlator.ingest([_alert(tenant=c.tenant_id), _alert(tenant=TENANT_B)])
    assert correlator.volume == 0 and view.incidents.list() == []


def test_grouping_suppression_and_metrics():
    _, c, view = _incident_repo()
    window = ApprovedChangeWindow(
        id="cw-1", start=NIGHT - timedelta(minutes=5), end=NIGHT + timedelta(hours=1), resource_ids=["r-maint"]
    )
    correlator = AlertCorrelator(c, view.incidents, FakeWindows([window]), view.audit, timedelta(minutes=10))
    a = lambda **kw: _alert(tenant=c.tenant_id, **kw)  # noqa: E731
    correlator.ingest(
        [
            a(at=NIGHT),
            a(at=NIGHT + timedelta(minutes=8)),  # same fingerprint inside the sliding window
            a(at=NIGHT + timedelta(minutes=16)),  # 8 minutes after the last one: still the same group
            a(at=NIGHT + timedelta(minutes=40)),  # gap above the window: second incident
            a(resource="r-maint", at=NIGHT + timedelta(minutes=1)),  # inside the change window: suppressed
            a(resource="r-maint", at=NIGHT + timedelta(hours=2)),  # after the window: grouped
        ]
    )
    assert [g.count for g in correlator.groups] == [3, 1, 1]
    assert len(view.incidents.list()) == 3
    assert [s.reason for s in correlator.suppressed] == ["change_window:cw-1"]
    assert [e.action for e in view.audit.list(resource_type="alert")] == ["alert.suppressed"]
    metrics = correlator.metrics()
    assert (metrics.volume, metrics.suppressed_count, metrics.actionable_backlog) == (6, 1, 3)
    assert metrics.deduplication_ratio == pytest.approx(1 - 3 / 5)
    assert AlertCorrelator(c, view.incidents, FakeWindows(), view.audit).metrics().deduplication_ratio is None


# --- on-call ----------------------------------------------------------------------------------------------------


def test_oncall_resolution_examples():
    schedule = OnCallSchedule(
        id="s1",
        rotation=[
            OnCallShift(user_id="ann", start=NIGHT - timedelta(hours=2), end=NIGHT + timedelta(hours=2)),
            OnCallShift(user_id="bob", start=NIGHT, end=NIGHT + timedelta(hours=8)),
            OnCallShift(user_id="cy", start=NIGHT + timedelta(hours=8), end=NIGHT + timedelta(hours=9)),
        ],
        escalation=["lead", "bob"],
    )
    result = resolve_oncall(schedule, NIGHT)
    assert result.primary == "bob" and result.escalation == ["lead", "ann", "cy"]
    uncovered = resolve_oncall(schedule, NIGHT + timedelta(days=3))
    assert uncovered.primary is None and uncovered.escalation == ["lead", "bob", "ann", "cy"]


# --- Night_Shift end to end -------------------------------------------------------------------------------------


class Rig:
    def __init__(self, suspended_scheduler=False, notifier_fails=False, queue_fails=False):
        self.repo = InMemoryRepository()
        tenant = self.repo.platform.tenants.create("acme")
        self.ctx = TenantContext(tenant.id, "night-bot", Role.admin)
        self.view = self.repo.for_tenant(self.ctx)
        registry = AgentRegistry()
        registry.register(IncidentAnalysisAgent())
        self.service = AgentService(registry, self.repo)
        self.sre = InMemorySreRepository()
        self.sre_view = self.sre.for_tenant(self.ctx)
        self.sre_view.oncall_schedules.create(
            OnCallSchedule(
                id="s1",
                rotation=[OnCallShift(user_id="ann", start=NIGHT - timedelta(hours=3), end=NIGHT + timedelta(hours=6))],
                escalation=["lead"],
            )
        )
        doc = {
            "dpe.tenant": self.ctx.tenant_id,
            "dpe.resource_id": "kafka-1",
            "dpe.component": "kafka",
            "metric": "kafka.consumer.lag",
            "value": 9000,
            "@timestamp": "2025-01-01T02:59:00Z",
        }
        self.gateway = ElasticsearchGateway(FakeES([doc]), lambda: OK_VERSION)
        self.queue, self.notifier = FakeWorkerQueue(queue_fails), FakeNotifier(notifier_fails)
        self.profiles = FakeProfiles({"dev"})
        self.locator = FakeLocator({"kafka-1": ResourceInfo(environment_id="dev", resource_type="kafka")})
        self.incident = self.view.incidents.create("high", "Consumer lag high", "kafka-1")

    def scheduler(self, ctx=None, enabled=True):
        return NightShiftScheduler(
            ctx=ctx or self.ctx,
            config=NightShiftConfig(enabled=enabled),
            analyzer=self.service,
            incidents=self.view.incidents,
            gateway=self.gateway,
            runbooks=RunbookCatalog(),
            profiles=self.profiles,
            locator=self.locator,
            worker_queue=self.queue,
            notifier=self.notifier,
            audit=self.view.audit,
            repo=self.sre.for_tenant(ctx or self.ctx),
        )

    def grant(self, **changes):
        base = dict(
            scope=StandingScope(environment_ids=["dev"], resource_types=["kafka"], runbook_ids=["lag-high"]),
            expires_at=NIGHT + timedelta(days=1),
            max_uses=1,
        )
        base.update(changes)
        return self.sre_view.standing_approvals.create(StandingApproval(**base))

    def actions(self):
        return [e.action for e in self.view.audit.list(resource_type="incident", resource_id=self.incident.id)]


def test_night_shift_enqueues_a_covered_runbook_only_through_the_worker_queue():
    rig = Rig()
    approval = rig.grant()
    result = rig.scheduler().tick(NIGHT)
    assert result.triaged == [rig.incident.id]
    ((queued_ctx, job),) = rig.queue.jobs
    assert queued_ctx == rig.ctx
    assert (job.runbook_id, job.environment_id, job.resource_id, job.standing_approval_id) == (
        "lag-high",
        "dev",
        "kafka-1",
        approval.id,
    )
    assert job.tenant_id == rig.ctx.tenant_id and job.kind == "worker_action"
    assert rig.sre_view.standing_approvals.get(approval.id).uses == 1
    assert "nightshift.runbook.enqueued" in rig.actions() and "nightshift.triage" in rig.actions()
    assert "nightshift.escalated" not in rig.actions()
    user, subject, body = rig.notifier.sent[0]
    assert user == "ann" and "triaged" in subject and "Consumers fall behind producers" in body


def test_night_shift_is_idempotent_per_incident_and_uses_each_approval_use_once():
    rig = Rig()
    rig.grant(max_uses=1)
    scheduler = rig.scheduler()
    scheduler.tick(NIGHT)
    assert scheduler.tick(NIGHT + timedelta(minutes=5)).triaged == []
    assert len(rig.queue.jobs) == 1 and len(rig.notifier.sent) == 1
    second = rig.view.incidents.create("high", "Lag again", "kafka-1")
    assert scheduler.tick(NIGHT + timedelta(minutes=10)).triaged == [second.id]
    assert len(rig.queue.jobs) == 1  # the only use was spent; the second incident was escalated instead
    assert "nightshift.escalated" in [
        e.action for e in rig.view.audit.list(resource_type="incident", resource_id=second.id)
    ]


@pytest.mark.parametrize(
    "setup,reason",
    [
        (lambda rig: None, "no_covering_standing_approval"),
        (
            lambda rig: rig.grant(
                scope=StandingScope(environment_ids=["dev"], resource_types=["kafka"], runbook_ids=["job-failures"])
            ),
            "no_covering_standing_approval",
        ),
        (lambda rig: rig.grant(expires_at=NIGHT - timedelta(minutes=1)), "no_covering_standing_approval"),
        (lambda rig: (rig.grant(), setattr(rig, "profiles", FakeProfiles())), "profile_prohibits_standing_approvals"),
        (lambda rig: (rig.grant(), rig.locator.mapping.clear()), "resource_not_found"),
    ],
)
def test_uncovered_runbook_escalates_pages_oncall_and_enqueues_nothing(setup, reason):
    rig = Rig()
    setup(rig)
    rig.scheduler().tick(NIGHT)
    assert rig.queue.jobs == []
    assert "nightshift.escalated" in rig.actions() and "nightshift.runbook.enqueued" not in rig.actions()
    event = [e for e in rig.view.audit.list(resource_id=rig.incident.id) if e.action == "nightshift.escalated"][0]
    assert event.metadata["reason"] == reason and event.metadata["user_id"] == "ann"
    assert rig.notifier.sent[0][0] == "ann" and "escalated" in rig.notifier.sent[0][1]


def test_suspended_tenant_never_runs_a_runbook_and_escalates_with_reason():
    rig = Rig()
    rig.grant()
    frozen = TenantContext(rig.ctx.tenant_id, "night-bot", Role.admin, TenantStatus.suspended)
    rig.scheduler(frozen).tick(NIGHT)
    assert rig.queue.jobs == []
    event = [e for e in rig.view.audit.list(resource_id=rig.incident.id) if e.action == "nightshift.escalated"][0]
    assert event.metadata["reason"] == "tenant_suspended"


def test_notifier_and_queue_failures_become_pending_decisions_not_exceptions():
    rig = Rig(notifier_fails=True)
    rig.scheduler().tick(NIGHT)
    record = rig.sre.for_tenant(rig.ctx).triage.get(rig.incident.id)
    assert any("notification to ann failed" in d for d in record.pending_decisions)
    rig = Rig(queue_fails=True)
    rig.grant()
    rig.scheduler().tick(NIGHT)
    record = rig.sre.for_tenant(rig.ctx).triage.get(rig.incident.id)
    assert any("enqueue_failed" in d for d in record.pending_decisions)


class FailingAnalyzer:
    def run(self, *args, **kwargs):
        raise RuntimeError("analysis down password=hunter2 api_key=abc123SECRET")


def _assert_no_secret(caplog, marker):
    assert marker in caplog.text
    assert "hunter2" not in caplog.text and "abc123SECRET" not in caplog.text


def test_failure_logs_never_contain_secret_shaped_exception_text(caplog):
    caplog.set_level(logging.WARNING)
    failing, _ = manager(client=FakeKibana(fail=True))
    failing.open_case(ctx(), CaseSpec(title="t"))
    _assert_no_secret(caplog, "sre management call failed")
    caplog.clear()
    rig = Rig(queue_fails=True)
    rig.grant()
    rig.scheduler().tick(NIGHT)
    _assert_no_secret(caplog, "runbook enqueue failed")
    caplog.clear()
    rig = Rig(notifier_fails=True)
    rig.scheduler().tick(NIGHT)
    _assert_no_secret(caplog, "notification failed")
    caplog.clear()
    rig = Rig()
    scheduler = rig.scheduler()
    scheduler.analyzer = FailingAnalyzer()
    scheduler.tick(NIGHT)
    _assert_no_secret(caplog, "incident analysis failed")


def test_night_shift_does_nothing_when_disabled_or_during_business_hours():
    rig = Rig()
    rig.grant()
    assert rig.scheduler(enabled=False).tick(NIGHT).triaged == []
    assert rig.scheduler().tick(DAY).triaged == []
    assert rig.queue.jobs == [] and rig.notifier.sent == []


def test_handover_report_has_the_notice_and_only_incidents_triaged_in_the_period():
    rig = Rig()
    rig.grant()
    old = rig.view.incidents.create("low", "Old and still open", "kafka-1")
    old_triage = rig.sre.for_tenant(rig.ctx).triage
    old_triage.create(TriageRecord(id=old.id, triaged_at=NIGHT - timedelta(days=2), actions=["earlier work"]))
    scheduler = rig.scheduler()
    scheduler.tick(NIGHT)
    result = scheduler.tick(DAY)
    report = result.handover
    assert report is not None and report.period_start == NIGHT and report.period_end == DAY
    content = report.content
    assert content.incidents_handled == [rig.incident.id]
    assert old.id not in content.incidents_handled + content.open_incidents
    assert content.open_incidents == [rig.incident.id]
    assert any("runbook lag-high enqueued" in a for a in content.actions_taken)
    assert content.notice == notice() and content.notice.startswith("Copyright (c)")
    assert rig.sre.for_tenant(rig.ctx).handover_reports.get(report.id) is not None
    assert scheduler.tick(DAY + timedelta(hours=1)).handover is None  # one report per shift


# --- hardening wave 2: reservation before enqueue --------------------------------------------------------------------
class _FailingAudit:
    """Audit sink whose first ``nightshift.runbook.enqueued`` append fails after the job was queued."""

    def __init__(self, inner):
        self.inner, self.failed = inner, False

    def append(self, action, resource_type, resource_id, metadata):
        if action == "nightshift.runbook.enqueued" and not self.failed:
            self.failed = True
            raise RuntimeError("audit store unavailable")
        return self.inner.append(action, resource_type, resource_id, metadata)


def _failing_audit_scheduler(rig, **extra):
    scheduler = rig.scheduler()
    scheduler.audit = _FailingAudit(rig.view.audit)
    for key, value in extra.items():
        setattr(scheduler, key, value)
    return scheduler


def test_night_shift_audit_failure_after_reservation_never_enqueues_twice():
    rig = Rig()
    rig.grant(max_uses=5)
    scheduler = _failing_audit_scheduler(rig)
    assert scheduler.tick(NIGHT).triaged == []  # the failure is contained and the triage is completed for review
    assert len(rig.queue.jobs) == 1
    scheduler.tick(NIGHT + timedelta(minutes=5))
    assert len(rig.queue.jobs) == 1
    assert rig.sre_view.triage.get(rig.incident.id) is not None


def test_night_shift_reserves_in_the_store_before_enqueue_and_never_enqueues_twice():
    from dpe_obs.sre.triage_store import StoreTriage
    rig = Rig()
    rig.grant(max_uses=5)
    seen = []
    original = rig.queue.enqueue_runbook

    def enqueue(ctx, job):
        seen.append(rig.view.triage.get(job.incident_id))
        return original(ctx, job)
    rig.queue.enqueue_runbook = enqueue
    scheduler = _failing_audit_scheduler(rig, triage=StoreTriage(rig.view.triage))
    scheduler.tick(NIGHT)
    assert [e.state if e else None for e in seen] == ["reserved"]  # reservation existed before the enqueue
    scheduler.tick(NIGHT + timedelta(minutes=5))
    assert len(rig.queue.jobs) == 1
    entry = rig.view.triage.get(rig.incident.id)
    assert entry.state == "done" and any("review manually" in d for d in entry.pending_decisions)
    healthy = rig.scheduler()
    healthy.triage = StoreTriage(rig.view.triage)
    assert healthy.tick(NIGHT + timedelta(minutes=10)).triaged == []


def test_night_shift_second_scheduler_cannot_take_a_reserved_incident():
    from dpe_obs.sre.triage_store import StoreTriage
    rig = Rig()
    rig.grant(max_uses=5)
    store = StoreTriage(rig.view.triage)
    assert store.reserve(rig.incident.id, NIGHT) is True
    scheduler = rig.scheduler()
    scheduler.triage = store
    assert scheduler.tick(NIGHT).triaged == [] and rig.queue.jobs == []


class RaisingGateway:
    def metrics(self, ctx, query):
        raise RuntimeError("gateway down password=hunter2 api_key=abc123SECRET")


def test_a_gateway_failure_escalates_and_leaves_no_reserved_incident():
    rig = Rig()
    rig.grant()
    rig.gateway = RaisingGateway()
    result = rig.scheduler().tick(NIGHT)
    assert result.triaged == [rig.incident.id]
    record = rig.sre.for_tenant(rig.ctx).triage.get(rig.incident.id)
    assert record is not None and record.summary != "reserved" and record.pending_decisions
    assert rig.queue.jobs == [] and "nightshift.escalated" in rig.actions()


def test_an_unexpected_failure_after_reservation_completes_the_triage_and_continues(caplog):
    caplog.set_level(logging.WARNING)
    rig = Rig()
    second = rig.view.incidents.create("high", "Second", "kafka-1")
    scheduler = rig.scheduler()
    original = scheduler.audit.append

    def flaky(action, resource_type, resource_id, metadata):
        if action == "nightshift.triage" and resource_id == rig.incident.id:
            raise RuntimeError("audit down password=hunter2")
        return original(action, resource_type, resource_id, metadata)

    scheduler.audit.append = flaky
    result = scheduler.tick(NIGHT)
    assert result.triaged == [second.id]
    record = rig.sre.for_tenant(rig.ctx).triage.get(rig.incident.id)
    assert record is not None and any("review manually" in d for d in record.pending_decisions)
    assert "hunter2" not in caplog.text and "RuntimeError" in caplog.text
    assert scheduler.tick(NIGHT + timedelta(minutes=5)).triaged == []


def test_the_end_of_shift_tick_writes_one_handover_report_even_when_run_twice():
    rig = Rig()
    rig.grant()
    scheduler = rig.scheduler()
    scheduler.tick(NIGHT)
    first = scheduler.tick(DAY).handover
    assert first is not None and first.id.startswith("shift-")
    rig.sre_view.set_shift_start(NIGHT)  # a second process still sees the same stored shift start
    second = scheduler.tick(DAY).handover
    assert second.id == first.id
    assert len(rig.sre.for_tenant(rig.ctx).handover_reports.list()) == 1
