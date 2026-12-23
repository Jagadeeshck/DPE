"""Worker loop: claim, run, heartbeat, retry with backoff, cancel and recover (state-backend.md invariants 9 to 11)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Callable, Protocol
from uuid import uuid4

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import TenantContext
from dpe_store.models import TERMINAL_RUN_STATUSES, DeploymentRun, RunAction, RunStatus
from dpe_store.protocol import Repository, StoreError, TenantRepository
from dpe_worker.logs import RunLogger
from dpe_worker.models import INTERNAL_ERROR, Job, JobResult, JobStatus, RetryPolicy, job_context
from dpe_worker.queue import Clock, JobQueue, utcnow


logger = logging.getLogger(__name__)


class ScheduledTick(Protocol):
    """Interval tasks that are not run-based jobs (``dpe_worker.scheduled.ScheduledTasks``)."""
    def maybe_tick(self) -> object: ...


class JobRunner(Protocol):
    def run(self, job: Job, ctx: TenantContext, secrets: SecretResolver) -> JobResult: ...


class Worker:
    """One worker. Every job runs with the TenantContext rebuilt from the job (multitenancy rule 9)."""

    def __init__(self, queue: JobQueue, repository: Repository, runner: JobRunner,
                 retry_policy: RetryPolicy | None = None, worker_id: str | None = None, clock: Clock = utcnow,
                 sleep: Callable[[float], None] = time.sleep, heartbeat_interval: float = 10.0,
                 stale_after: float = 60.0, secrets: SecretResolver | None = None, idle_sleep: float = 1.0,
                 redactor: Redactor | None = None, scheduled: ScheduledTick | None = None) -> None:
        self.queue = queue
        self.repository = repository
        self.runner = runner
        self.policy = retry_policy or RetryPolicy()
        self.worker_id = worker_id or f"worker-{uuid4().hex[:12]}"
        self._clock = clock
        self._sleep = sleep
        self._heartbeat_interval = heartbeat_interval
        self._stale_after = stale_after
        self._secrets = secrets or SecretResolver()
        self._idle_sleep = idle_sleep
        self._redactor = redactor or Redactor()
        self._scheduled = scheduled
        self.scheduled_failures = 0

    # ---- loop -------------------------------------------------------------------------------------------
    def run_once(self) -> bool:
        """Claim and process one job. Returns False when nothing was claimable."""
        job = self.queue.claim(self.worker_id)
        if job is None:
            return False
        self._process(job)
        return True

    def run_until_idle(self, max_jobs: int | None = None) -> int:
        done = 0
        while (max_jobs is None or done < max_jobs) and self.run_once():
            done += 1
        return done

    def run_forever(self, stop: threading.Event) -> None:
        self.recover(own_jobs=True)
        next_recovery = self._clock() + timedelta(seconds=self._stale_after / 2)
        while not stop.is_set():
            self._tick_scheduled()
            if not self.run_once():
                self._sleep(self._idle_sleep)
            if self._clock() >= next_recovery:
                self.recover()
                next_recovery = self._clock() + timedelta(seconds=self._stale_after / 2)

    def _tick_scheduled(self) -> None:
        if self._scheduled is None:
            return
        try:
            self._scheduled.maybe_tick()
        except Exception as exc:  # noqa: BLE001 - scheduled tasks must never stop the job loop
            self.scheduled_failures += 1
            logger.error("scheduled tick failed: %s", self._redactor.scrub_text(type(exc).__name__))

    # ---- one job ----------------------------------------------------------------------------------------
    def _process(self, job: Job) -> None:
        ctx = job_context(job)
        tenant_repo = self.repository.for_tenant(ctx)
        logger = RunLogger(tenant_repo, job.run_id, self._redactor)
        run = tenant_repo.runs.get(job.run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            self.queue.complete(job.id, JobStatus.cancelled, error="run_not_active")
            return
        if job.cancel_requested:
            self._finish_cancelled(job, tenant_repo, run, logger)
            return
        try:
            if run.status == RunStatus.queued:
                tenant_repo.runs.transition(run.id, RunStatus.running)
            elif run.status != RunStatus.running:
                self.queue.complete(job.id, JobStatus.failed, error="run_not_runnable")
                return
        except StoreError as exc:  # suspended tenant, run changed under us: end the job without executing
            self.queue.complete(job.id, JobStatus.failed, error=type(exc).__name__)
            return

        stop = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job.id, stop), daemon=True)
        beat.start()
        try:
            result = self._run(job, ctx)
        finally:
            stop.set()
            beat.join(timeout=5)
        try:
            self._finish(job, tenant_repo, run, logger, result)
        except StoreError as exc:  # the run was changed or the tenant suspended while the job ran
            self.queue.complete(job.id, JobStatus.failed, error=type(exc).__name__)

    def _run(self, job: Job, ctx: TenantContext) -> JobResult:
        try:
            return self.runner.run(job, ctx, self._secrets)
        except Exception as exc:  # never lose the job: report a redacted, non-retryable failure
            return JobResult(False, INTERNAL_ERROR, False,
                             message=self._redactor.scrub_text(f"{type(exc).__name__}: {exc}"))

    def _heartbeat(self, job_id: str, stop: threading.Event) -> None:
        while not stop.wait(self._heartbeat_interval):
            try:
                self.queue.heartbeat(job_id)
            except Exception:  # a failed beat must not kill the worker thread; the next beat retries
                continue

    def _finish(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun, logger: RunLogger,
                result: JobResult) -> None:
        if result.cancelled:
            self._finish_cancelled(job, tenant_repo, run, logger)
            return
        if result.ok:
            outputs = self._redactor.scrub(result.outputs)
            tenant_repo.runs.transition(run.id, RunStatus.succeeded, outputs=outputs)
            self.queue.complete(job.id, JobStatus.succeeded)
            return
        code = result.error_code or INTERNAL_ERROR
        if result.change_started and result.retryable:
            self._finish_needs_review(job, tenant_repo, run, logger, code)
            return
        if self.policy.should_retry(job.attempts, result.retryable, job.max_attempts):
            delay = self.policy.delay(job.attempts)
            logger.log("warning", f"attempt {job.attempts} failed with {code}; retrying", code=code,
                       attempt=job.attempts, delay_seconds=delay)
            self.queue.requeue(job.id, delay, error=code)
            return
        logger.log("error", f"run failed with {code}", code=code, attempts=job.attempts,
                   detail=self._redactor.scrub_text(result.message))
        tenant_repo.runs.transition(run.id, RunStatus.failed, error=code)
        self.queue.complete(job.id, JobStatus.failed, error=code)

    def _finish_needs_review(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun, logger: RunLogger,
                             code: str) -> None:
        """A retryable failure after apply or destroy started is never re-run: a person reviews the run."""
        logger.log("error", f"{job.action} failed with a retryable error after it started; needs review", code=code,
                   attempts=job.attempts)
        tenant_repo.runs.transition(run.id, RunStatus.interrupted)
        tenant_repo.runs.transition(run.id, RunStatus.needs_review)
        self.queue.complete(job.id, JobStatus.needs_review, error=code)

    def _finish_cancelled(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun,
                          logger: RunLogger) -> None:
        logger.log("warning", "run cancelled")
        tenant_repo.runs.transition(run.id, RunStatus.cancelled)
        self.queue.complete(job.id, JobStatus.cancelled)

    # ---- recovery ---------------------------------------------------------------------------------------
    def recover(self, own_jobs: bool = False) -> int:
        """Resolve interrupted jobs. ``own_jobs`` also interrupts jobs this worker id still holds (restart).

        A plan run goes ``interrupted`` then ``queued`` and its job is requeued. An apply or destroy run goes to
        ``needs_review`` and its job is never requeued. Returns the number of jobs resolved.
        """
        stale_before = self._clock() - timedelta(seconds=self._stale_after)
        resolved = 0
        for job in self.queue.recover_stale(stale_before, self.worker_id if own_jobs else None):
            try:
                if self._resolve(job):
                    resolved += 1
            except StoreError:
                continue  # for example a suspended tenant: the job stays interrupted and is retried next time
        return resolved

    def _resolve(self, job: Job) -> bool:
        ctx = job_context(job)
        tenant_repo = self.repository.for_tenant(ctx)
        run = tenant_repo.runs.get(job.run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            self.queue.complete(job.id, JobStatus.cancelled, error="run_not_active")
            return True
        logger = RunLogger(tenant_repo, run.id, self._redactor)
        requeue = job.action == RunAction.plan.value
        target_run = RunStatus.queued if requeue else RunStatus.needs_review
        if run.status == RunStatus.running:
            tenant_repo.runs.transition(run.id, RunStatus.interrupted)
            run = tenant_repo.runs.get(run.id) or run
        if run.status == RunStatus.interrupted:
            tenant_repo.runs.transition(run.id, target_run)
        elif run.status not in (RunStatus.queued, RunStatus.needs_review):
            return False
        logger.log("warning", "job was interrupted; " + ("plan requeued" if requeue else "apply needs review"),
                   job_id=job.id, attempts=job.attempts)
        self.queue.resolve_interrupted(job.id, JobStatus.queued if requeue else JobStatus.needs_review)
        return True
