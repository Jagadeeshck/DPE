"""Worker lifecycle: outcomes, retry backoff, cancellation, recovery and tenant rules. Injected clock, no sleeps."""
from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time

import pytest

from dpe.secrets import SecretResolver
from dpe.tenancy import TenantStatus
from dpe_providers import default_registry
from dpe_state import ModePolicy
from dpe_store.models import RunAction, RunStatus
from dpe_worker import (
    InMemoryJobQueue, JobResult, JobStatus, RetryPolicy, SubprocessExecutor, TerraformJobRunner, Worker, cancel_run,
    read_logs,
)
from worker_world import CRED_VALUE, FakeClock, FakeExecutor, FakeIssuer, ScriptedRunner, make_world, make_worker

OK = JobResult(True, outputs={"bucket": "orders"})
RETRYABLE = JobResult(False, "terraform_failed", True)


def _enqueue(world, queue, action=RunAction.plan, **kwargs):
    run = world.new_run(action)
    return run, queue.enqueue(run.id, world.ctx, **kwargs)


def test_success_marks_job_and_run_succeeded_with_outputs():
    world = make_world()
    worker, queue = make_worker(world, ScriptedRunner([OK]))
    run, job = _enqueue(world, queue)
    assert worker.run_once() is True and worker.run_once() is False
    assert queue.get(job.id).status == JobStatus.succeeded
    done = world.t.runs.get(run.id)
    assert (done.status, done.outputs, done.attempts) == (RunStatus.succeeded, {"bucket": "orders"}, 1)


def test_retry_keeps_run_running_and_backs_off_exponentially():
    world = make_world()
    clock = FakeClock()
    policy = RetryPolicy(max_attempts=3, base_delay=2.0, factor=2.0, max_delay=5.0)
    worker, queue = make_worker(world, ScriptedRunner([RETRYABLE, RETRYABLE, RETRYABLE, OK]), clock=clock,
                                retry_policy=policy)
    run, job = _enqueue(world, queue, max_attempts=3)
    delays = []
    for _ in range(4):
        assert worker.run_once() is True
        current = queue.get(job.id)
        if current.status == JobStatus.queued:
            delays.append((current.next_attempt_at - clock.now()).total_seconds())
            assert world.t.runs.get(run.id).status == RunStatus.running
            assert worker.run_once() is False  # not due yet
            clock.advance(delays[-1])
    assert delays == [2.0, 4.0, 5.0]  # capped at max_delay
    assert queue.get(job.id).status == JobStatus.succeeded and world.t.runs.get(run.id).attempts == 1
    assert policy.delay(1) == 2.0 and policy.should_retry(3, True, 3) and not policy.should_retry(4, True, 3)


@pytest.mark.parametrize("action", [RunAction.apply, RunAction.destroy])
def test_retryable_failure_after_apply_or_destroy_started_goes_to_needs_review_without_a_retry(action):
    world = make_world()
    runner = ScriptedRunner([JobResult(False, "terraform_failed", True, change_started=True), OK])
    worker, queue = make_worker(world, runner, clock=FakeClock())
    run, job = _enqueue(world, queue, action, max_attempts=3)
    assert worker.run_once() is True
    assert (queue.get(job.id).status, queue.get(job.id).last_error) == (JobStatus.needs_review, "terraform_failed")
    assert world.t.runs.get(run.id).status == RunStatus.needs_review
    assert "needs review" in read_logs(world.t, run.id)[-1].message
    assert worker.run_once() is False and runner.calls == 1


@pytest.mark.parametrize("action", [RunAction.apply, RunAction.destroy])
def test_retryable_failure_before_apply_or_destroy_started_retries_within_the_bound(action):
    world = make_world()
    runner = ScriptedRunner([RETRYABLE, RETRYABLE, OK])
    clock = FakeClock()
    worker, queue = make_worker(world, runner, clock=clock, retry_policy=RetryPolicy(max_attempts=2, base_delay=1.0))
    run, job = _enqueue(world, queue, action, max_attempts=2)
    for _ in range(3):
        worker.run_once()
        clock.advance(10_000)
    assert runner.calls == 3 and world.t.runs.get(run.id).status == RunStatus.succeeded


def test_non_retryable_failure_after_apply_started_still_fails_the_run():
    world = make_world()
    runner = ScriptedRunner([JobResult(False, "terraform_failed", False, change_started=True)])
    worker, queue = make_worker(world, runner)
    run, job = _enqueue(world, queue, RunAction.apply)
    worker.run_once()
    assert (queue.get(job.id).status, world.t.runs.get(run.id).status) == (JobStatus.failed, RunStatus.failed)


def test_non_retryable_failure_fails_the_run_with_the_code_and_logs_it():
    world = make_world()
    worker, queue = make_worker(world, ScriptedRunner([JobResult(False, "validation_failed", False, message="bad")]))
    run, job = _enqueue(world, queue)
    worker.run_once()
    failed = world.t.runs.get(run.id)
    assert (failed.status, failed.error) == (RunStatus.failed, "validation_failed")
    assert (queue.get(job.id).status, queue.get(job.id).last_error) == (JobStatus.failed, "validation_failed")
    assert read_logs(world.t, run.id)[-1].fields["code"] == "validation_failed"


def test_runner_exception_becomes_a_redacted_non_retryable_failure():
    class Boom:
        def run(self, job, ctx, secrets):
            raise RuntimeError(f"token=abc123secret {CRED_VALUE}")

    world = make_world()
    from dpe.secrets import Redactor
    worker, queue = make_worker(world, Boom(), redactor=Redactor([CRED_VALUE]))
    run, job = _enqueue(world, queue)
    worker.run_once()
    assert world.t.runs.get(run.id).error == "internal_error"
    dump = json.dumps([r.model_dump(mode="json") for r in read_logs(world.t, run.id)])
    assert CRED_VALUE not in dump and "abc123secret" not in dump


def test_cancelled_while_queued_is_never_executed():
    world = make_world()
    runner = ScriptedRunner([OK])
    worker, queue = make_worker(world, runner)
    run, job = _enqueue(world, queue)
    assert cancel_run(queue, world.repo, world.ctx, run.id) is True
    assert worker.run_once() is False and runner.calls == 0
    assert world.t.runs.get(run.id).status == RunStatus.cancelled


def test_cancel_flag_set_after_claim_before_start_cancels_run():
    world = make_world()
    runner = ScriptedRunner([OK])
    worker, queue = make_worker(world, runner)
    run, job = _enqueue(world, queue)
    claimed = queue.claim("other")
    queue.request_cancel(claimed.id)
    worker._process(queue.get(claimed.id))
    assert runner.calls == 0
    assert (world.t.runs.get(run.id).status, queue.get(job.id).status) == (RunStatus.cancelled, JobStatus.cancelled)


def test_runner_reporting_cancelled_ends_job_and_run_cancelled():
    world = make_world()
    worker, queue = make_worker(world, ScriptedRunner([JobResult(False, cancelled=True)]))
    run, job = _enqueue(world, queue)
    worker.run_once()
    assert (world.t.runs.get(run.id).status, queue.get(job.id).status) == (RunStatus.cancelled, JobStatus.cancelled)


def test_suspended_tenant_job_ends_without_executing():
    world = make_world()
    runner = ScriptedRunner([OK])
    worker, queue = make_worker(world, runner)
    run, job = _enqueue(world, queue)
    world.repo.platform.tenants.set_status(world.ctx.tenant_id, TenantStatus.suspended)
    worker.run_once()
    assert runner.calls == 0
    assert (queue.get(job.id).status, queue.get(job.id).last_error) == (JobStatus.failed, "TenantSuspendedError")
    assert world.t.runs.get(run.id).status == RunStatus.queued


def test_terminal_run_ends_job_without_executing():
    world = make_world()
    runner = ScriptedRunner([OK])
    worker, queue = make_worker(world, runner)
    run, job = _enqueue(world, queue)
    world.t.runs.transition(run.id, RunStatus.cancelled)
    worker.run_once()
    assert runner.calls == 0 and queue.get(job.id).status == JobStatus.cancelled


def test_heartbeat_thread_beats_while_the_runner_works():
    beats = threading.Event()

    class Queue(InMemoryJobQueue):
        def heartbeat(self, job_id):
            beats.set()
            return super().heartbeat(job_id)

    class Waiting:
        def run(self, job, ctx, secrets):
            assert beats.wait(timeout=10)
            return OK

    world = make_world()
    clock = FakeClock()
    queue = Queue(world.repo, clock.now)
    worker = Worker(queue, world.repo, Waiting(), clock=clock.now, heartbeat_interval=0.01)
    _enqueue(world, queue)
    assert worker.run_once() is True and beats.is_set()


# ---- recovery ---------------------------------------------------------------------------------------------
def _running_job(world, action, clock, worker_id="dead-worker"):
    queue = InMemoryJobQueue(world.repo, clock.now)
    run, _ = _enqueue(world, queue, action)
    job = queue.claim(worker_id)
    world.t.runs.transition(run.id, RunStatus.running)
    return queue, run, job


def test_stale_plan_job_is_requeued_and_its_run_goes_back_to_queued():
    world, clock = make_world(), FakeClock()
    queue, run, job = _running_job(world, RunAction.plan, clock)
    clock.advance(120)
    worker = Worker(queue, world.repo, ScriptedRunner([OK]), clock=clock.now, stale_after=60.0)
    assert worker.recover() == 1
    assert (queue.get(job.id).status, world.t.runs.get(run.id).status) == (JobStatus.queued, RunStatus.queued)
    assert "plan requeued" in read_logs(world.t, run.id)[-1].message
    assert worker.run_once() is True
    assert world.t.runs.get(run.id).status == RunStatus.succeeded


@pytest.mark.parametrize("action", [RunAction.apply, RunAction.destroy])
def test_stale_apply_or_destroy_goes_to_needs_review_and_is_never_requeued(action):
    world, clock = make_world(), FakeClock()
    queue, run, job = _running_job(world, action, clock)
    clock.advance(120)
    runner = ScriptedRunner([OK])
    worker = Worker(queue, world.repo, runner, clock=clock.now, stale_after=60.0)
    assert worker.recover() == 1
    assert queue.get(job.id).status == JobStatus.needs_review
    assert world.t.runs.get(run.id).status == RunStatus.needs_review
    clock.advance(10_000)
    assert worker.recover() == 0 and worker.run_once() is False and runner.calls == 0


def test_fresh_heartbeat_is_not_recovered():
    world, clock = make_world(), FakeClock()
    queue, run, job = _running_job(world, RunAction.plan, clock)
    clock.advance(30)
    worker = Worker(queue, world.repo, ScriptedRunner([OK]), clock=clock.now, stale_after=60.0)
    assert worker.recover() == 0 and queue.get(job.id).status == JobStatus.running


def test_restarted_worker_recovers_its_own_jobs_by_worker_id():
    world, clock = make_world(), FakeClock()
    queue, run, job = _running_job(world, RunAction.plan, clock, worker_id="worker-1")
    other = queue.enqueue(world.new_run().id, world.ctx)
    queue.claim("worker-2")
    restarted = Worker(queue, world.repo, ScriptedRunner([OK]), worker_id="worker-1", clock=clock.now,
                       stale_after=60.0)
    assert restarted.recover(own_jobs=True) == 1
    assert queue.get(job.id).status == JobStatus.queued and queue.get(other.id).status == JobStatus.running


def test_recovery_of_a_suspended_tenant_leaves_the_job_interrupted_and_retries_later():
    world, clock = make_world(), FakeClock()
    queue, run, job = _running_job(world, RunAction.plan, clock)
    clock.advance(120)
    world.repo.platform.tenants.set_status(world.ctx.tenant_id, TenantStatus.suspended)
    worker = Worker(queue, world.repo, ScriptedRunner([OK]), clock=clock.now, stale_after=60.0)
    assert worker.recover() == 0 and queue.get(job.id).status == JobStatus.interrupted
    world.repo.platform.tenants.set_status(world.ctx.tenant_id, TenantStatus.active)
    assert worker.recover() == 1 and queue.get(job.id).status == JobStatus.queued


# ---- secrets never reach logs, outputs or errors ------------------------------------------------------------
def _terraform_worker(world, executor, tmp_path, **kwargs):
    clock = FakeClock()
    queue = InMemoryJobQueue(world.repo, clock.now)
    runner = TerraformJobRunner(world.repo, default_registry(), executor, FakeIssuer(), world.backend_factory(),
                                ModePolicy(), queue, str(tmp_path), **kwargs)
    worker = Worker(queue, world.repo, runner, clock=clock.now, heartbeat_interval=3600.0, secrets=SecretResolver(),
                    retry_policy=RetryPolicy(max_attempts=0))
    return worker, queue


def test_credentials_never_appear_in_logs_outputs_or_error(tmp_path):
    world = make_world()
    leaky = [f"token {CRED_VALUE} leaked", f"AWS_SECRET={CRED_VALUE}", "plain line"]
    executor = FakeExecutor({"plan": (1, leaky)})
    worker, queue = _terraform_worker(world, executor, tmp_path)
    run, job = _enqueue(world, queue)
    worker.run_once()
    failed = world.t.runs.get(run.id)
    assert failed.status == RunStatus.failed
    dump = json.dumps([r.model_dump(mode="json") for r in read_logs(world.t, run.id)]) + str(failed.error)
    assert CRED_VALUE not in dump and "plain line" in dump

    run2, _ = _enqueue(world, queue, RunAction.apply)
    out = {"url": {"sensitive": False, "value": f"https://x/{CRED_VALUE}"}}
    executor.script = {"output": (0, [json.dumps(out)])}
    worker.run_once()
    done = world.t.runs.get(run2.id)
    assert done.status == RunStatus.succeeded and CRED_VALUE not in json.dumps(done.outputs)


# ---- real process end to end ------------------------------------------------------------------------------
def _fake_terraform(tmp_path) -> str:
    """A stand-in terraform binary: plan blocks until killed, everything else succeeds."""
    path = tmp_path / "terraform"
    path.write_text(f"#!{sys.executable}\n"
                    "import os, sys, time\n"
                    "if sys.argv[1] == 'plan':\n"
                    "    open(os.path.join(os.environ['TF_MARKER_DIR'], 'started'), 'w').write(str(os.getpid()))\n"
                    "    time.sleep(120)\n"
                    "print('done', sys.argv[1])\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def test_cancelling_a_running_job_terminates_the_child_and_ends_job_and_run_cancelled(tmp_path):
    markers = tmp_path / "markers"
    markers.mkdir()
    world = make_world()
    clock = FakeClock()
    queue = InMemoryJobQueue(world.repo, clock.now)

    class Issuer(FakeIssuer):
        def issue(self, tenant_repo, account, resolver, ctx, run_id=None):
            creds = super().issue(tenant_repo, account, resolver, ctx, run_id)
            return type(creds)(account_id=creds.account_id, env={**creds.env, "TF_MARKER_DIR": str(markers)})

    runner = TerraformJobRunner(world.repo, default_registry(), SubprocessExecutor(grace_seconds=5, poll_interval=0.02),
                                Issuer(), world.backend_factory(), ModePolicy(), queue, str(tmp_path / "work"),
                                terraform_bin=_fake_terraform(tmp_path))
    worker = Worker(queue, world.repo, runner, clock=clock.now, heartbeat_interval=3600.0)
    run, job = _enqueue(world, queue)
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    deadline = time.monotonic() + 30
    while not (markers / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    pid = int((markers / "started").read_text())
    assert cancel_run(queue, world.repo, world.ctx, run.id) is True
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert (queue.get(job.id).status, world.t.runs.get(run.id).status) == (JobStatus.cancelled, RunStatus.cancelled)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_full_run_with_a_real_child_process_succeeds(tmp_path):
    world = make_world()
    clock = FakeClock()
    queue = InMemoryJobQueue(world.repo, clock.now)
    path = tmp_path / "terraform"
    path.write_text(f"#!{sys.executable}\nimport sys\nprint('ran', sys.argv[1])\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    runner = TerraformJobRunner(world.repo, default_registry(), SubprocessExecutor(poll_interval=0.02), FakeIssuer(),
                                world.backend_factory(), ModePolicy(), queue, str(tmp_path / "work"),
                                terraform_bin=str(path))
    worker = Worker(queue, world.repo, runner, clock=clock.now, heartbeat_interval=3600.0)
    run, job = _enqueue(world, queue)
    worker.run_once()
    assert world.t.runs.get(run.id).status == RunStatus.succeeded
    messages = [r.message for r in read_logs(world.t, run.id)]
    assert "ran init" in messages and "ran plan" in messages
