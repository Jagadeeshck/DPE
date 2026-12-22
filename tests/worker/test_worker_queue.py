"""Job queue behaviour, in memory and on PostgreSQL (the ``repo`` fixture runs both)."""
from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from dpe.tenancy import TenantStatus
from dpe_store import ConflictError, TenantSuspendedError
from dpe_store.models import RunAction, RunStatus
from dpe_worker import JobNotFoundError, JobStatus, cancel_run
from worker_world import FakeClock, make_world


@pytest.fixture
def clock():
    return FakeClock()


def _queue_with_jobs(repo, queue_factory, clock, count):
    world = make_world(repo)
    queue = queue_factory(clock)
    jobs = []
    for _ in range(count):
        run = world.new_run()
        jobs.append(queue.enqueue(run.id, world.ctx))
        clock.advance(1)
    return world, queue, jobs


def test_enqueue_snapshots_action_account_and_requester(repo, queue_factory, clock):
    world = make_world(repo)
    run = world.new_run(RunAction.apply)
    job = queue_factory(clock).enqueue(run.id, world.ctx, max_attempts=4)
    assert (job.action, job.account_id, job.status) == ("apply", world.account.id, JobStatus.queued)
    assert (job.max_attempts, job.attempts, job.requested_by, job.requested_role) == (4, 0, "user-1", "admin")


def test_one_active_job_per_run(repo, queue_factory, clock):
    world = make_world(repo)
    run = world.new_run()
    queue = queue_factory(clock)
    queue.enqueue(run.id, world.ctx)
    with pytest.raises(ConflictError):
        queue.enqueue(run.id, world.ctx)


def test_claim_is_oldest_first_and_counts_attempts(repo, queue_factory, clock):
    _, queue, jobs = _queue_with_jobs(repo, queue_factory, clock, 3)
    claimed = [queue.claim("w1") for _ in range(3)]
    assert [j.id for j in claimed] == [j.id for j in jobs]
    assert all(j.status == JobStatus.running and j.attempts == 1 and j.worker_id == "w1" for j in claimed)
    assert queue.claim("w1") is None


def test_claim_skips_jobs_not_due_yet(repo, queue_factory, clock):
    _, queue, _ = _queue_with_jobs(repo, queue_factory, clock, 1)
    job = queue.claim("w1")
    queue.requeue(job.id, 30, error="throttled")
    assert queue.claim("w1") is None
    clock.advance(31)
    again = queue.claim("w2")
    assert (again.id, again.attempts, again.worker_id, again.last_error) == (job.id, 2, "w2", "throttled")


def test_eight_workers_claim_each_job_exactly_once(repo, queue_factory, clock):
    count = 24
    _, queue, jobs = _queue_with_jobs(repo, queue_factory, clock, count)
    claims: list[tuple[str, str]] = []
    guard = threading.Lock()
    barrier = threading.Barrier(8)

    def work(worker_id: str) -> None:
        barrier.wait()
        while True:
            job = queue.claim(worker_id)
            if job is None:
                return
            with guard:
                claims.append((job.id, worker_id))

    threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(job_id for job_id, _ in claims) == sorted(j.id for j in jobs)


def test_heartbeat_updates_only_running_jobs(repo, queue_factory, clock):
    _, queue, jobs = _queue_with_jobs(repo, queue_factory, clock, 1)
    assert queue.heartbeat(jobs[0].id) is False
    job = queue.claim("w1")
    clock.advance(20)
    assert queue.heartbeat(job.id) is True
    assert queue.get(job.id).heartbeat_at == clock.now()
    queue.complete(job.id, JobStatus.succeeded)
    assert queue.heartbeat(job.id) is False


def test_cancel_queued_job_cancels_job_and_run(repo, queue_factory, clock):
    world = make_world(repo)
    run = world.new_run()
    queue = queue_factory(clock)
    job = queue.enqueue(run.id, world.ctx)
    assert cancel_run(queue, repo, world.ctx, run.id) is True
    assert queue.get(job.id).status == JobStatus.cancelled
    assert world.t.runs.get(run.id).status == RunStatus.cancelled
    assert queue.claim("w1") is None


def test_cancel_running_job_sets_flag_only(repo, queue_factory, clock):
    world = make_world(repo)
    run = world.new_run()
    queue = queue_factory(clock)
    job = queue.enqueue(run.id, world.ctx)
    queue.claim("w1")
    world.t.runs.transition(run.id, RunStatus.running)
    assert cancel_run(queue, repo, world.ctx, run.id) is True
    current = queue.get(job.id)
    assert (current.status, current.cancel_requested) == (JobStatus.running, True)
    assert world.t.runs.get(run.id).status == RunStatus.running


def test_cancel_of_finished_job_is_a_no_op(repo, queue_factory, clock):
    world = make_world(repo)
    run = world.new_run()
    queue = queue_factory(clock)
    job = queue.enqueue(run.id, world.ctx)
    queue.claim("w1")
    queue.complete(job.id, JobStatus.succeeded)
    assert queue.request_cancel(job.id).status == JobStatus.succeeded
    assert queue.get(job.id).cancel_requested is False
    assert cancel_run(queue, repo, world.ctx, run.id) is False


def test_stale_running_job_is_interrupted_and_can_be_requeued(repo, queue_factory, clock):
    _, queue, _ = _queue_with_jobs(repo, queue_factory, clock, 2)
    stale = queue.claim("w1")
    clock.advance(100)
    fresh = queue.claim("w2")
    cutoff = clock.now() - timedelta(seconds=60)
    interrupted = queue.recover_stale(cutoff)
    assert [j.id for j in interrupted] == [stale.id]
    assert queue.get(fresh.id).status == JobStatus.running
    queue.resolve_interrupted(stale.id, JobStatus.queued)
    again = queue.claim("w3")
    assert (again.id, again.attempts) == (stale.id, 2)


def test_restart_recovers_own_jobs_by_worker_id(repo, queue_factory, clock):
    _, queue, _ = _queue_with_jobs(repo, queue_factory, clock, 2)
    mine, other = queue.claim("w1"), queue.claim("w2")
    interrupted = queue.recover_stale(clock.now() - timedelta(seconds=60), worker_id="w1")
    assert [j.id for j in interrupted] == [mine.id]
    assert queue.get(other.id).status == JobStatus.running


def test_needs_review_job_is_never_claimed(repo, queue_factory, clock):
    _, queue, _ = _queue_with_jobs(repo, queue_factory, clock, 1)
    job = queue.claim("w1")
    queue.recover_stale(clock.now() + timedelta(seconds=1))
    queue.resolve_interrupted(job.id, JobStatus.needs_review)
    assert queue.get(job.id).status == JobStatus.needs_review
    assert queue.claim("w2") is None
    queue.requeue(job.id, 0)
    assert queue.get(job.id).status == JobStatus.needs_review


# Multitenancy: cross-tenant read, update and delete-equivalent look like a missing job.
def test_cross_tenant_enqueue_get_and_cancel_look_missing(repo, queue_factory, clock):
    a, b = make_world(repo), make_world(repo)
    queue = queue_factory(clock)
    run_a = a.new_run()
    job_a = queue.enqueue(run_a.id, a.ctx)
    with pytest.raises(JobNotFoundError):
        queue.enqueue(run_a.id, b.ctx)
    with pytest.raises(JobNotFoundError):
        queue.enqueue("00000000-0000-4000-8000-0000000000aa", b.ctx)
    assert queue.get(job_a.id, b.ctx.tenant_id) is None
    assert queue.get_for_run(b.ctx.tenant_id, run_a.id) is None
    assert queue.request_cancel(job_a.id, b.ctx.tenant_id) is None
    assert cancel_run(queue, repo, b.ctx, run_a.id) is False
    assert queue.get(job_a.id).status == JobStatus.queued
    assert a.t.runs.get(run_a.id).status == RunStatus.queued


def test_suspended_tenant_cannot_enqueue_or_cancel(repo, queue_factory, clock):
    world = make_world(repo)
    queue = queue_factory(clock)
    queued_run, other_run = world.new_run(), world.new_run()
    job = queue.enqueue(queued_run.id, world.ctx)
    repo.platform.tenants.set_status(world.ctx.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        queue.enqueue(other_run.id, world.ctx)
    with pytest.raises(TenantSuspendedError):
        cancel_run(queue, repo, world.ctx, queued_run.id)
    assert queue.get(job.id).status == JobStatus.queued


# Worker flows against the queue and repository of each kind (memory and PostgreSQL).
def _worker(world, queue, clock, runner, **kwargs):
    from dpe_worker import Worker
    return Worker(queue, world.repo, runner, clock=clock.now, heartbeat_interval=3600.0, stale_after=60.0, **kwargs)


def test_worker_runs_a_plan_to_success_and_retries_to_the_limit(repo, queue_factory, clock):
    from dpe_worker import JobResult, RetryPolicy
    from worker_world import ScriptedRunner
    world = make_world(repo)
    queue = queue_factory(clock)
    runner = ScriptedRunner([JobResult(False, "terraform_failed", True)])
    worker = _worker(world, queue, clock, runner, retry_policy=RetryPolicy(max_attempts=2, base_delay=1.0))
    run = world.new_run()
    job = queue.enqueue(run.id, world.ctx, max_attempts=2)
    for _ in range(6):
        worker.run_once()
        clock.advance(100)
    assert runner.calls == 3
    assert (queue.get(job.id).status, world.t.runs.get(run.id).status, world.t.runs.get(run.id).error) == (
        JobStatus.failed, RunStatus.failed, "terraform_failed")

    ok = ScriptedRunner([JobResult(True, outputs={"k": "v"})])
    worker2 = _worker(world, queue, clock, ok)
    run2 = world.new_run()
    queue.enqueue(run2.id, world.ctx)
    assert worker2.run_once() is True
    assert world.t.runs.get(run2.id).outputs == {"k": "v"}


def test_worker_recovery_requeues_plan_and_sends_apply_to_needs_review(repo, queue_factory, clock):
    from worker_world import ScriptedRunner
    from dpe_worker import JobResult
    world = make_world(repo)
    queue = queue_factory(clock)
    plan_run, apply_run = world.new_run(RunAction.plan), world.new_run(RunAction.apply)
    plan_job = queue.enqueue(plan_run.id, world.ctx)
    clock.advance(1)
    apply_job = queue.enqueue(apply_run.id, world.ctx)
    queue.claim("dead-1")
    queue.claim("dead-1")
    world.t.runs.transition(plan_run.id, RunStatus.running)
    world.t.runs.transition(apply_run.id, RunStatus.running)
    clock.advance(120)
    runner = ScriptedRunner([JobResult(True)])
    worker = _worker(world, queue, clock, runner)
    assert worker.recover() == 2
    assert queue.get(plan_job.id).status == JobStatus.queued
    assert world.t.runs.get(plan_run.id).status == RunStatus.queued
    assert queue.get(apply_job.id).status == JobStatus.needs_review
    assert world.t.runs.get(apply_run.id).status == RunStatus.needs_review
    assert worker.run_once() is True and worker.run_once() is False
    assert world.t.runs.get(plan_run.id).status == RunStatus.succeeded and runner.calls == 1


def test_restarted_worker_recovers_its_own_running_jobs(repo, queue_factory, clock):
    from worker_world import ScriptedRunner
    from dpe_worker import JobResult
    world = make_world(repo)
    queue = queue_factory(clock)
    run = world.new_run()
    job = queue.enqueue(run.id, world.ctx)
    queue.claim("worker-7")
    world.t.runs.transition(run.id, RunStatus.running)
    worker = _worker(world, queue, clock, ScriptedRunner([JobResult(True)]), worker_id="worker-7")
    assert worker.recover() == 0  # heartbeat is fresh: nothing is stale yet
    assert worker.recover(own_jobs=True) == 1
    assert (queue.get(job.id).status, world.t.runs.get(run.id).status) == (JobStatus.queued, RunStatus.queued)
