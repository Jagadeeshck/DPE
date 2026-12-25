"""Worker-side Night_Shift adapters: locator, runbook queue, dispatch runner and notifier."""
from __future__ import annotations
from datetime import timedelta
from types import SimpleNamespace
import pytest
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.incidents.notify import NotificationService
from dpe_obs.sre import RunbookCatalog, StandingScope
from dpe_obs.sre.models import RunbookJob
from dpe_store.memory import TenantSuspendedError
from dpe_worker import InMemoryJobQueue
from dpe_worker.models import Job, JobResult, JobStatus
from dpe_worker.nightshift import (
    APPROVAL_INVALID, EXECUTOR_UNAVAILABLE, ChannelNotifier, RepositoryResourceLocator, RunbookDispatchRunner,
    RunbookJobQueue,
)
from nightshift_world import NIGHT, Clock, FakeExecutor, FakeInner, NightWorld


@pytest.fixture
def world(repo):
    return NightWorld(repo)


def _job(world, approval_id, **changes):
    runbook = RunbookCatalog().get("lag-high")
    base = dict(tenant_id=world.tenant_id, incident_id=world.incidents[0].id, runbook_id="lag-high",
                kind=runbook.kind, action=runbook.action, params=dict(runbook.params),
                environment_id=world.environment.id, resource_id=world.resource.id, resource_type="kafka",
                risk="low", standing_approval_id=approval_id)
    base.update(changes)
    return RunbookJob(**base)


def _queued(repo, world, approval, clock, consume=True):
    if consume:  # the scheduler spends one use before it enqueues
        world.sre.standing_approvals.consume(approval.id, NIGHT)
    queue = InMemoryJobQueue(repo, clock.now) if not hasattr(repo, "engine") else None
    if queue is None:
        from dpe_worker import PostgresJobQueue
        queue = PostgresJobQueue(repo, clock.now)
    job_id = RunbookJobQueue(repo, queue).enqueue_runbook(world.ctx, _job(world, approval.id))
    job = queue.get(job_id, world.tenant_id)
    return queue, job


def test_locator_finds_by_id_and_external_id_and_hides_retired_and_foreign_resources(repo, world):
    locator = RepositoryResourceLocator(repo)
    expected = ("kafka", world.environment.id)
    for key in (world.resource.id, "kafka-ext-1"):
        info = locator.locate(world.ctx, key)
        assert (info.resource_type, info.environment_id) == expected
    other = NightWorld(repo)
    assert locator.locate(other.ctx, world.resource.id) is None
    world.t.platform_resources.retire(world.resource.id)
    assert locator.locate(world.ctx, world.resource.id) is None
    assert locator.locate(world.ctx, "missing") is None


def test_runbook_queue_creates_a_marked_apply_run_and_one_job(repo, world):
    clock = Clock()
    approval = world.grant()
    queue, job = _queued(repo, world, approval, clock)
    run = world.t.runs.get(job.run_id)
    assert run.incident_id == world.incidents[0].id and run.action.value == "apply"
    marker = run.outputs["runbook"]
    assert marker["runbook_id"] == "lag-high" and marker["standing_approval_id"] == approval.id
    assert "tenant_id" not in marker
    assert job.status == JobStatus.queued and job.requested_by == world.ctx.user_id


def test_runbook_queue_refuses_a_suspended_tenant_and_an_environment_without_blueprint(repo, world):
    queue = InMemoryJobQueue(repo) if not hasattr(repo, "engine") else None
    if queue is None:
        from dpe_worker import PostgresJobQueue
        queue = PostgresJobQueue(repo)
    approval = world.grant()
    adapter = RunbookJobQueue(repo, queue)
    project = world.t.projects.create("bare")
    bare = world.t.environments.create(project.id, "bare")
    with pytest.raises(LookupError):
        adapter.enqueue_runbook(world.ctx, _job(world, approval.id, environment_id=bare.id))
    repo.platform.tenants.set_status(world.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        adapter.enqueue_runbook(world.ctx, _job(world, approval.id))


def _run(repo, world, queue, job, runner):
    ctx = TenantContext(job.tenant_id, job.requested_by, Role(job.requested_role), TenantStatus.active)
    return runner.run(job, ctx, SecretResolver())


def test_dispatch_runner_delegates_an_unmarked_run_and_executes_a_verified_one(repo, world):
    clock = Clock()
    approval = world.grant()
    queue, job = _queued(repo, world, approval, clock)
    inner, executor = FakeInner(), FakeExecutor()
    runner = RunbookDispatchRunner(repo, inner, executor, clock=clock.now)
    result = _run(repo, world, queue, job, runner)
    assert result.ok and result.outputs["executed"] == "scale_consumers" and len(executor.calls) == 1
    assert inner.calls == 0
    plain = world.t.runs.create(world.t.blueprints.latest(world.environment.id).id,
                                world.t.runs.get(job.run_id).action)
    delegating = SimpleNamespace(run=lambda *a: JobResult(True, message="inner"))
    other_job = Job(**{**job.__dict__, "run_id": plain.id})
    assert _run(repo, world, queue, other_job, RunbookDispatchRunner(repo, delegating, executor)).message == "inner"


def test_dispatch_runner_without_an_executor_fails_closed_and_never_calls_inner(repo, world):
    clock = Clock()
    queue, job = _queued(repo, world, world.grant(), clock)
    inner = FakeInner()
    result = _run(repo, world, queue, job, RunbookDispatchRunner(repo, inner, None, clock=clock.now))
    assert (result.ok, result.error_code, result.retryable) == (False, EXECUTOR_UNAVAILABLE, False)
    assert inner.calls == 0


@pytest.mark.parametrize("case", ["expired", "uncounted", "wrong_environment", "wrong_runbook", "wrong_type",
                                  "suspended", "deleted"])
def test_dispatch_runner_rejects_an_approval_that_does_not_cover_the_run(repo, world, case):
    clock = Clock()
    approval = world.grant()
    queue, job = _queued(repo, world, approval, clock, consume=case != "uncounted")
    if case == "expired":
        clock.value = NIGHT + timedelta(days=3)
    elif case == "deleted":
        world.sre.standing_approvals.delete(approval.id)
    elif case == "uncounted":
        pass
    elif case == "suspended":
        repo.platform.tenants.set_status(world.tenant_id, TenantStatus.suspended)
    else:
        scope = {"wrong_environment": StandingScope(environment_ids=["x"], resource_types=["kafka"],
                                                    runbook_ids=["lag-high"]),
                 "wrong_runbook": StandingScope(environment_ids=[world.environment.id], resource_types=["kafka"],
                                                runbook_ids=["job-failures"]),
                 "wrong_type": StandingScope(environment_ids=[world.environment.id], resource_types=["rdbms"],
                                             runbook_ids=["lag-high"])}[case]
        world.sre.standing_approvals.delete(approval.id)
        replacement = world.grant(scope=scope)
        run = world.t.runs.get(job.run_id)
        marker = {**run.outputs["runbook"], "standing_approval_id": replacement.id}
        world.sre.standing_approvals.consume(replacement.id, NIGHT)
        world.t.runs.update(run.id, outputs={"runbook": marker})
    inner, executor = FakeInner(), FakeExecutor()
    result = _run(repo, world, queue, job, RunbookDispatchRunner(repo, inner, executor, clock=clock.now))
    assert (result.ok, result.error_code) == (False, APPROVAL_INVALID)
    assert executor.calls == [] and inner.calls == 0


def test_notifier_raises_when_no_channel_delivered_and_sends_the_nightshift_payload(repo):
    empty = NightWorld(repo, channel=False)
    service = NotificationService(repo, SecretResolver(), Redactor(), empty.sender)
    with pytest.raises(RuntimeError, match="no channel delivered"):
        ChannelNotifier(service).notify(empty.ctx, "ann", "s", "b")
    sent = NightWorld(repo)
    service = NotificationService(repo, SecretResolver({"aws-secretsmanager": sent.backend}), Redactor(), sent.sender)
    ChannelNotifier(service).notify(sent.ctx, "ann", "subject", "body")
    message = sent.sender.sent[0]["message"]
    assert message["event"] == "incident.opened" and message["kind"] == "nightshift" and message["user_id"] == "ann"
