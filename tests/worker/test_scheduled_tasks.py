"""ScheduledTasks: interval ticking from Worker.run_forever, per-tenant isolation and incident clearance."""
from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.access.service import AccessService
from dpe_store import InMemoryRepository
from dpe_store.models import IncidentState, RunAction, RunStatus
from dpe_worker import InMemoryJobQueue, ScheduledTasks, Worker
from dpe_worker.scheduled import ScheduledTasks as DirectScheduledTasks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "access"))
from access_fakes import Clock, FakeNotifier, PermissionTrackingClient, WritePolicy, make_provider  # noqa: E402

START = datetime(2030, 1, 1, tzinfo=timezone.utc)


class _Observation:
    def __init__(self, healthy):
        self.healthy = healthy
        self.calls = 0

    def is_healthy(self, ctx, resource_id, since, now):
        self.calls += 1
        return self.healthy


def _service(repo, clock) -> AccessService:
    provider, _ = make_provider(PermissionTrackingClient())
    return AccessService(repo, provider, SecretResolver({}), Redactor(), WritePolicy(), FakeNotifier(), clock)


def test_lazy_export_is_the_same_class() -> None:
    assert ScheduledTasks is DirectScheduledTasks


def test_maybe_tick_runs_on_the_interval_only() -> None:
    repo, clock = InMemoryRepository(), Clock()
    repo.platform.tenants.create("acme")
    tasks = ScheduledTasks(repo, _service(repo, clock), clock=clock, interval=timedelta(seconds=30))
    assert tasks.maybe_tick() is not None
    assert tasks.maybe_tick() is None
    clock.advance(seconds=29)
    assert tasks.maybe_tick() is None
    clock.advance(seconds=2)
    assert tasks.maybe_tick() is not None


def test_run_forever_ticks_the_scheduled_tasks_without_job_rows() -> None:
    repo = InMemoryRepository()
    repo.platform.tenants.create("acme")
    queue = InMemoryJobQueue(repo)
    stop, ticks = threading.Event(), []

    class Probe:
        def maybe_tick(self):
            ticks.append(1)
            stop.set()

    worker = Worker(queue, repo, runner=None, sleep=lambda _s: None, scheduled=Probe())  # type: ignore[arg-type]
    worker.run_forever(stop)
    assert ticks == [1]


def test_a_failing_tick_does_not_stop_the_worker_loop() -> None:
    repo = InMemoryRepository()
    stop, calls = threading.Event(), []

    class Broken:
        def maybe_tick(self):
            calls.append(1)
            if len(calls) == 2:
                stop.set()
            raise RuntimeError("boom")

    worker = Worker(InMemoryJobQueue(repo), repo, runner=None, sleep=lambda _s: None,  # type: ignore[arg-type]
                    scheduled=Broken())
    worker.run_forever(stop)
    assert len(calls) == 2


def test_one_failing_tenant_does_not_stop_the_others() -> None:
    repo, clock = InMemoryRepository(), Clock()
    first = repo.platform.tenants.create("a")
    second = repo.platform.tenants.create("b")
    service = _service(repo, clock)
    seen: list[str] = []
    original = service.for_job

    def for_job():
        job = original()
        grant = job.grant_approved

        def failing(ctx):
            seen.append(ctx.tenant_id)
            if ctx.tenant_id == first.id:
                raise RuntimeError("boom")
            return grant(ctx)
        job.grant_approved = failing  # type: ignore[method-assign]
        return job
    service.for_job = for_job  # type: ignore[method-assign]
    result = ScheduledTasks(repo, service, clock=clock).tick()
    assert set(seen) == {first.id, second.id}
    assert result.tenants[first.id].error == "RuntimeError" and result.tenants[second.id].error is None


def test_every_job_gets_its_own_redactor_fork() -> None:
    repo, clock = InMemoryRepository(), Clock()
    service = _service(repo, clock)
    one, two = service.for_job(), service.for_job()
    assert one.redactor is not service.redactor and one.redactor is not two.redactor


def _incident_with_applied_remediation(repo, tenant_id: str):
    ctx = TenantContext(tenant_id, "admin", Role.admin)
    tenant_repo = repo.for_tenant(ctx)
    project = tenant_repo.projects.create("p")
    env = tenant_repo.environments.create(project.id, "e", __import__("dpe_store.models", fromlist=["x"])
                                          .EnvironmentType.development)
    blueprint = tenant_repo.blueprints.create_version(project.id, env.id, [], {})
    incident = tenant_repo.incidents.create("high", "t", "res-1", "ref-1", env.id)
    run = tenant_repo.runs.create(blueprint.id, RunAction.apply, incident_id=incident.id)
    tenant_repo.runs.transition(run.id, RunStatus.running)
    tenant_repo.runs.transition(run.id, RunStatus.succeeded)
    return tenant_repo, incident


def test_clearance_is_evaluated_on_the_tick_after_the_observation_window() -> None:
    repo, clock = InMemoryRepository(), Clock()
    tenant = repo.platform.tenants.create("acme")
    tenant_repo, incident = _incident_with_applied_remediation(repo, tenant.id)
    source = _Observation(True)
    tasks = ScheduledTasks(repo, _service(repo, clock), source, clock=lambda: datetime.now(timezone.utc) + offset[0])
    offset = [timedelta(0)]
    assert tasks.tick().tenants[tenant.id].cleared == 0
    assert tenant_repo.incidents.get(incident.id).state != IncidentState.cleared
    offset[0] = timedelta(hours=1)
    assert tasks.tick().tenants[tenant.id].cleared == 1
    assert tenant_repo.incidents.get(incident.id).state == IncidentState.cleared


def test_suspended_tenants_are_not_evaluated_for_clearance() -> None:
    repo, clock = InMemoryRepository(), Clock()
    tenant = repo.platform.tenants.create("acme")
    _incident_with_applied_remediation(repo, tenant.id)
    repo.platform.tenants.set_status(tenant.id, TenantStatus.suspended)
    source = _Observation(True)
    ScheduledTasks(repo, _service(repo, clock), source, clock=lambda: datetime.now(timezone.utc)
                   + timedelta(hours=1)).tick()
    assert source.calls == 0
def test_tick_retries_failed_sre_syncs_for_active_tenants_only() -> None:
    from dpe_obs.sre.management import AlertRuleSpec, SreManager
    from dpe_obs.sre.sync import SreSync
    from dpe_obs.version import evaluate_versions
    class Kibana:
        def __init__(self) -> None:
            self.rules: list[str] = []
        def put_alert_rule(self, space, rule_id, body):
            self.rules.append(rule_id)
            return {}
    repo, clock, kibana = InMemoryRepository(), Clock(), Kibana()
    active, suspended = repo.platform.tenants.create("active"), repo.platform.tenants.create("suspended")
    spec = AlertRuleSpec(id="cpu", name="cpu", metric="cpu", threshold=1.0).model_dump(mode="json")
    for tenant in (active, suspended):
        ctx = TenantContext(tenant.id, "api", Role.admin, TenantStatus.active)
        store = repo.for_tenant(ctx).sre
        store.config_put("alert_rule", "cpu", spec)
        store.config_mark("alert_rule", "cpu", "observability_unavailable")
    repo.platform.tenants.set_status(suspended.id, TenantStatus.suspended)
    sync = SreSync(SreManager(kibana, lambda: evaluate_versions("9.6.1", "9.6.1")),
                   lambda c: repo.for_tenant(c).sre, clock=lambda: datetime.now(timezone.utc) + timedelta(hours=1))
    result = ScheduledTasks(repo, _service(repo, clock), clock=clock, sre_sync=sync).tick()
    assert result.tenants[active.id].sre_retried == 1 and result.tenants[suspended.id].sre_retried == 0
    assert kibana.rules == [f"{active.id}-cpu"]
    for tenant, state in ((active, "synced"), (suspended, "sync_failed")):
        ctx = TenantContext(tenant.id, "api", Role.admin, TenantStatus.active)
        assert repo.for_tenant(ctx).sre.config_get("alert_rule", "cpu").sync_state == state
