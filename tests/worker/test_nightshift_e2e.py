"""Night_Shift through the scheduled worker, the job queue and the job worker, on memory and PostgreSQL."""
from __future__ import annotations
import threading
from datetime import timedelta
import pytest
from dpe.tenancy import TenantStatus
from dpe_obs.sre import StandingScope
from dpe_store.models import RunStatus
from dpe_worker import Worker
from dpe_worker.models import JobStatus
from dpe_worker.nightshift import RunbookDispatchRunner
from nightshift_world import DAY, NIGHT, Clock, FakeExecutor, FakeInner, NightWorld, make_tasks

# The loser of the race sees the spent approval either as exhausted (conditional update lost) or as not covering.
SPENT = {"standing_approval_exhausted", "no_covering_standing_approval"}
SECRET_MARKERS = ("password", "api_key", "secret_value")


def _run_worker(repo, queue, clock, executor, inner):
    worker = Worker(queue, repo, RunbookDispatchRunner(repo, inner, executor, clock=clock.now), clock=clock.now,
                    sleep=lambda _s: None, heartbeat_interval=3600.0)
    return worker.run_until_idle()


def test_happy_path_triage_runbook_job_worker_and_handover(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    world = NightWorld(repo)
    other = NightWorld(repo, settings={})  # another tenant that did not enable Night_Shift
    approval = world.grant()
    tasks = make_tasks(repo, queue, clock, world)
    result = tasks.tick()
    assert result.tenants[world.tenant_id].nightshift_triaged == 1
    assert result.tenants[other.tenant_id].nightshift_triaged == 0
    assert result.tenants[world.tenant_id].error is None
    (job,) = world.jobs(queue)
    assert job.status == JobStatus.queued and job.tenant_id == world.tenant_id
    assert world.sre.standing_approvals.get(approval.id).uses == 1
    assert world.t.triage.get(world.incidents[0].id).state == "done"
    assert other.t.runs.list() == [] and other.t.triage.list() == []  # nothing crossed to the other tenant
    assert world.sender.sent and world.sender.sent[0]["message"]["user_id"] == "ann"
    assert "nightshift.runbook.enqueued" in world.actions(world.incidents[0].id)
    # a second tick does not triage or enqueue again
    clock.value = NIGHT + timedelta(minutes=5)
    assert tasks.tick().tenants[world.tenant_id].nightshift_triaged == 0
    assert len(world.jobs(queue)) == 1
    # the job worker runs it through the executor, never the terraform runner
    executor, inner = FakeExecutor(), FakeInner()
    assert _run_worker(repo, queue, clock, executor, inner) >= 1
    assert len(executor.for_tenant(world.tenant_id)) == 1 and inner.calls == 0
    run = world.t.runs.get(job.run_id)
    assert run.status == RunStatus.succeeded and run.incident_id == world.incidents[0].id
    assert run.outputs["executed"] == "scale_consumers" and run.outputs["runbook"]["runbook_id"] == "lag-high"
    # the end of the shift writes the handover, once
    clock.value = DAY
    handover = tasks.tick() and world.sre.handover_reports.list()
    assert len(handover) == 1
    content = handover[0].content
    assert content.incidents_handled == [world.incidents[0].id]
    assert any("lag-high" in a and job.id in a for a in content.actions_taken)
    tasks.tick()
    assert len(world.sre.handover_reports.list()) == 1
    audit = world.t.audit.list()
    assert all(e.tenant_id == world.tenant_id for e in audit)
    assert not any(m in str(e.metadata).lower() for e in audit for m in SECRET_MARKERS)


def test_escalation_without_a_covering_approval_notifies_and_executes_nothing(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    world = NightWorld(repo)
    tasks = make_tasks(repo, queue, clock, world)
    assert tasks.tick().tenants[world.tenant_id].nightshift_triaged == 1
    assert world.t.runs.list() == [] and world.jobs(queue) == []
    record = world.t.triage.get(world.incidents[0].id)
    assert any("no_covering_standing_approval" in d for d in record.pending_decisions)
    assert world.sender.sent and "escalated" in world.sender.sent[0]["message"]["subject"]
    assert world.sender.sent[0]["message"]["user_id"] == "ann"
    executor = FakeExecutor()
    _run_worker(repo, queue, clock, executor, FakeInner())
    assert executor.for_tenant(world.tenant_id) == []


def test_suspended_tenant_is_escalated_and_nothing_is_executed(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    world = NightWorld(repo)
    world.grant()
    repo.platform.tenants.set_status(world.tenant_id, TenantStatus.suspended)
    tasks = make_tasks(repo, queue, clock, world)
    assert tasks.tick().tenants[world.tenant_id].error is None
    assert world.t.runs.list() == [] and world.jobs(queue) == []
    events = [e for e in world.t.audit.list(resource_id=world.incidents[0].id) if e.action == "nightshift.escalated"]
    assert events and events[0].metadata["reason"] == "tenant_suspended"
    assert world.sre.standing_approvals.list()[0].uses == 0
    executor = FakeExecutor()
    _run_worker(repo, queue, clock, executor, FakeInner())
    assert executor.for_tenant(world.tenant_id) == []


def test_the_dispatch_runner_refuses_a_run_whose_approval_was_spent_elsewhere_or_expired(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    world = NightWorld(repo)
    approval = world.grant()
    make_tasks(repo, queue, clock, world).tick()
    clock.value = NIGHT + timedelta(days=2)  # the approval expired before the worker picked the job up
    executor = FakeExecutor()
    _run_worker(repo, queue, clock, executor, FakeInner())
    (job,) = world.jobs(queue)
    assert executor.for_tenant(world.tenant_id) == []
    assert job.status == JobStatus.failed and job.last_error == "standing_approval_invalid"
    assert world.sre.standing_approvals.get(approval.id).uses == 1


def test_a_failing_tenant_is_counted_and_the_other_tenants_are_still_triaged(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    broken = NightWorld(repo, settings={"night_shift": {"enabled": True, "timezone": "Not/AZone"}})
    good = NightWorld(repo)
    good.grant()
    result = make_tasks(repo, queue, clock, good).tick()
    assert result.tenants[broken.tenant_id].nightshift_errors == 1 and result.tenants[broken.tenant_id].error
    assert result.tenants[good.tenant_id].nightshift_triaged == 1 and result.tenants[good.tenant_id].error is None
    assert len(good.jobs(queue)) == 1 and broken.t.triage.list() == []


def test_no_job_is_queued_without_a_blueprint_and_the_incident_is_escalated(repo, queue_factory):
    clock = Clock()
    queue = queue_factory(clock)
    world = NightWorld(repo)
    project = world.t.projects.create("empty")
    bare = world.t.environments.create(project.id, "bare")
    world.t.governance_profiles.set(bare.id, allow_standing_approvals=True)
    world.t.platform_resources.retire(world.resource.id)
    moved = world.t.platform_resources.register("kafka", "aws", "kafka-ext-2", "other", bare.id)
    incident = world.t.incidents.create("high", "No blueprint", moved.id)
    world.grant(scope=StandingScope(environment_ids=[bare.id], resource_types=["kafka"], runbook_ids=["lag-high"]))
    make_tasks(repo, queue, clock, world).tick()
    events = [e for e in world.t.audit.list(resource_id=incident.id) if e.action == "nightshift.escalated"]
    assert events and events[0].metadata["reason"] == "enqueue_failed"
    assert world.jobs(queue) == []


@pytest.fixture
def two_repos(postgres_url):
    from sqlalchemy import text
    from dpe_store.postgres import PostgresRepository
    one, two = PostgresRepository(postgres_url), PostgresRepository(postgres_url)
    with one.engine.begin() as conn:
        conn.execute(text("DELETE FROM jobs"))
    yield one, two
    one.dispose()
    two.dispose()


def _parallel(fns):
    barrier = threading.Barrier(len(fns))
    errors: list[BaseException] = []

    def go(fn):
        try:
            barrier.wait(timeout=30)
            fn()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=go, args=(fn,)) for fn in fns]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not errors, errors


def test_two_scheduled_workers_on_one_postgres_act_exactly_once(two_repos):
    from dpe_worker import PostgresJobQueue
    one, two = two_repos
    clock = Clock()
    world = NightWorld(one, incidents=6)
    world.grant(max_uses=3)
    queues = [PostgresJobQueue(one, clock.now), PostgresJobQueue(two, clock.now)]
    tasks = [make_tasks(r, q, clock, world) for r, q in ((one, queues[0]), (two, queues[1]))]
    _parallel([t.tick for t in tasks])
    ids = {i.id for i in world.incidents}
    assert {e.incident_id for e in world.t.triage.list()} == ids and len(world.t.triage.list()) == 6
    runs = [r for r in world.t.runs.list() if r.outputs.get("runbook")]
    assert len(runs) == 3 and len({r.incident_id for r in runs}) == 3  # one job per incident, 3 uses spent
    assert len(world.jobs(queues[0])) == 3
    assert world.sre.standing_approvals.list()[0].uses == 3
    audit = [e for e in world.t.audit.list() if e.action.startswith("nightshift.")]
    assert sum(e.action == "nightshift.triage" for e in audit) == 6
    assert sum(e.action == "nightshift.runbook.enqueued" for e in audit) == 3
    escalated = [e for e in audit if e.action == "nightshift.escalated"]
    assert len(escalated) == 3 and {e.metadata["reason"] for e in escalated} <= SPENT
    clock.value = DAY
    _parallel([t.tick for t in tasks])
    assert len(world.sre.handover_reports.list()) == 1


def test_the_last_use_of_a_standing_approval_is_spent_once_by_two_workers(two_repos):
    from dpe_worker import PostgresJobQueue
    one, two = two_repos
    clock = Clock()
    world = NightWorld(one, incidents=2)
    world.grant(max_uses=1)
    tasks = [make_tasks(r, PostgresJobQueue(r, clock.now), clock, world) for r in (one, two)]
    _parallel([t.tick for t in tasks])
    runs = [r for r in world.t.runs.list() if r.outputs.get("runbook")]
    assert len(runs) == 1 and world.sre.standing_approvals.list()[0].uses == 1
    reasons = [e.metadata["reason"] for e in world.t.audit.list() if e.action == "nightshift.escalated"]
    assert len(reasons) == 1 and set(reasons) <= SPENT
