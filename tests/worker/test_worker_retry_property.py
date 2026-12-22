"""Property 19: retry bound, through the real worker loop and in-memory queue."""
from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from dpe_store.models import RunStatus
from dpe_worker import JobResult, JobStatus, RetryPolicy
from worker_world import FakeClock, ScriptedRunner, make_world, make_worker

OUTCOMES = {
    "success": JobResult(True, outputs={"k": "v"}),
    "retryable": JobResult(False, "terraform_failed", True),
    "non_retryable": JobResult(False, "validation_failed", False),
}


def _drive(limit: int, script: list[str]):
    world = make_world()
    runner = ScriptedRunner([OUTCOMES[name] for name in script])
    clock = FakeClock()
    policy = RetryPolicy(max_attempts=limit, base_delay=1.0)
    worker, queue = make_worker(world, runner, clock=clock, retry_policy=policy)
    run = world.new_run()
    job = queue.enqueue(run.id, world.ctx, max_attempts=limit)
    for _ in range(limit + 5):
        if not worker.run_once():
            clock.advance(10_000)  # past any backoff delay
            if not worker.run_once():
                break
    return world, runner, queue.get(job.id), world.t.runs.get(run.id)


# Feature: dpe-multitenant-platform, Property 19: Retry bound
@settings(max_examples=100, deadline=None)
@given(limit=st.integers(min_value=0, max_value=5),
       script=st.lists(st.sampled_from(sorted(OUTCOMES)), min_size=1, max_size=8))
def test_attempts_never_exceed_limit_plus_one_and_stop_on_success_or_non_retryable(limit, script):
    world, runner, job, run = _drive(limit, script)
    assert runner.calls <= limit + 1
    assert job.attempts == runner.calls
    first_end = next((i for i, name in enumerate(script) if name != "retryable"), None)
    if first_end is not None and first_end <= limit:
        assert runner.calls == first_end + 1  # nothing runs after a success or a non-retryable failure
        ended = script[first_end]
        assert job.status == (JobStatus.succeeded if ended == "success" else JobStatus.failed)
        assert run.status == (RunStatus.succeeded if ended == "success" else RunStatus.failed)
    else:
        assert runner.calls == limit + 1  # retryable every time up to the limit
        assert (job.status, run.status) == (JobStatus.failed, RunStatus.failed)
    if run.status == RunStatus.failed:
        assert run.error in ("terraform_failed", "validation_failed")


# Feature: dpe-multitenant-platform, Property 19: Retry bound
@settings(max_examples=100, deadline=None)
@given(limit=st.integers(min_value=0, max_value=5))
def test_always_retryable_runs_exactly_limit_plus_one_times(limit):
    world, runner, job, run = _drive(limit, ["retryable"])
    assert runner.calls == limit + 1
    assert (job.status, run.status, run.error) == (JobStatus.failed, RunStatus.failed, "terraform_failed")
