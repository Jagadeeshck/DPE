"""Worker loop: claim, run, heartbeat, retry with backoff, cancel and recover (state-backend.md invariants 9 to 11)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Callable, Protocol
from uuid import uuid4

from dpe.secrets import Redactor, SecretResolver
from dpe.telemetry import Telemetry, bind_context, get_telemetry, init_telemetry
from dpe.tenancy import TenantContext
from dpe_obs.telemetry import RunTelemetry
from dpe_store.models import TERMINAL_RUN_STATUSES, DeploymentRun, RunAction, RunStatus
from dpe_store.protocol import Repository, StoreError, TenantRepository
from dpe_worker.logs import RunLogger
from dpe_worker.models import INTERNAL_ERROR, Job, JobResult, JobStatus, RetryPolicy, job_context
from dpe_worker.queue import Clock, JobQueue, utcnow


logger = logging.getLogger(__name__)


class GovernanceReconciler(Protocol):
    """``GovernanceService`` as the worker uses it (``dpe_api.governance.deps.build_governance_for_job``)."""
    def finalize_quietly(self, change_request_id: str) -> None: ...


GovernanceFactory = Callable[[str], "GovernanceReconciler | None"]


class ScheduledTick(Protocol):
    """Interval tasks that are not run-based jobs (``dpe_worker.scheduled.ScheduledTasks``)."""
    def maybe_tick(self) -> object: ...


class PostApplyObservability(Protocol):
    """``dpe_obs.post_apply.ObservabilityProvisioner`` as the worker uses it. Must not raise."""

    def after_apply(self, ctx: TenantContext, run: DeploymentRun, tenant_repo: TenantRepository) -> bool: ...


class JobRunner(Protocol):
    def run(self, job: Job, ctx: TenantContext, secrets: SecretResolver) -> JobResult: ...


class Worker:
    """One worker. Every job runs with the TenantContext rebuilt from the job (multitenancy rule 9)."""

    def __init__(self, queue: JobQueue, repository: Repository, runner: JobRunner,
                 retry_policy: RetryPolicy | None = None, worker_id: str | None = None, clock: Clock = utcnow,
                 sleep: Callable[[float], None] = time.sleep, heartbeat_interval: float = 10.0,
                 stale_after: float = 60.0, secrets: SecretResolver | None = None, idle_sleep: float = 1.0,
                 redactor: Redactor | None = None, scheduled: ScheduledTick | None = None,
                 telemetry: Telemetry | None = None, run_telemetry: RunTelemetry | None = None,
                 governance: GovernanceFactory | None = None,
                 observability: PostApplyObservability | None = None) -> None:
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
        self._governance = governance
        self._observability = observability
        self.scheduled_failures = 0
        self._telemetry = telemetry
        self._run_telemetry = run_telemetry or RunTelemetry()
        self._outcome = "failed"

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
        if self._telemetry is None:
            init_telemetry("dpe-worker")  # JSON logs always; OTLP export only when OTEL_EXPORTER_OTLP_* is set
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
        """Run one claimed job inside a span, with job metrics and log context (tenant_id, run_id)."""
        telemetry = self._telemetry or get_telemetry()
        ctx = job_context(job)
        run = self.repository.for_tenant(ctx).runs.get(job.run_id)
        attributes = {"dpe.tenant": job.tenant_id, "dpe.run_id": job.run_id, "dpe.action": job.action,
                      "dpe.project": run.project_id if run else "",
                      "dpe.environment": run.environment_id if run else ""}
        metric_attributes = {k: v for k, v in attributes.items() if k != "dpe.run_id"}  # run ids are unbounded
        self._outcome = "failed"
        started = time.perf_counter()
        telemetry.jobs["claimed"].add(1, metric_attributes)
        with bind_context(tenant_id=job.tenant_id, run_id=job.run_id):
            try:
                with telemetry.span("dpe.worker.job", {**attributes, "dpe.job_id": job.id,
                                                       "dpe.attempt": job.attempts}) as span:
                    try:
                        self._process_job(job, ctx)
                    finally:
                        span.set_attribute("dpe.job.outcome", self._outcome)
            finally:
                telemetry.jobs[self._outcome].add(1, metric_attributes)
                telemetry.job_duration.record(time.perf_counter() - started, {**metric_attributes,
                                                                              "dpe.job.outcome": self._outcome})

    def _process_job(self, job: Job, ctx: TenantContext) -> None:
        tenant_repo = self.repository.for_tenant(ctx)
        logger = RunLogger(tenant_repo, job.run_id, self._redactor)
        run = tenant_repo.runs.get(job.run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            self._outcome = "cancelled"
            self.queue.complete(job.id, JobStatus.cancelled, error="run_not_active")
            return
        if job.cancel_requested:
            self._finish_cancelled(job, tenant_repo, run, logger)
            self._finalize_governance(job, tenant_repo, run.id)
            return
        try:
            if run.status == RunStatus.queued:
                tenant_repo.runs.transition(run.id, RunStatus.running)
                self._emit(job, run, RunStatus.queued, RunStatus.running)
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
        self._finalize_governance(job, tenant_repo, run.id)

    def _finalize_governance(self, job: Job, tenant_repo: TenantRepository, run_id: str) -> None:
        """Close the change request of a governed apply or destroy that just reached a terminal state.

        Never fails the job: a governance error is audited by ``finalize_quietly`` and the scheduled tick retries.
        """
        if self._governance is None or job.action not in (RunAction.apply.value, RunAction.destroy.value):
            return
        try:
            current = tenant_repo.runs.get(run_id)
            if current is None or current.status not in TERMINAL_RUN_STATUSES:
                return
            governance = self._governance(job.tenant_id)
            if governance is None:
                return
            for record in tenant_repo.change_requests.list():
                if record.apply_run_id == run_id:
                    governance.finalize_quietly(record.id)
        except Exception as exc:  # noqa: BLE001 - governance bookkeeping must never fail the job
            logger.error("governance finalize failed: %s", self._redactor.scrub_text(type(exc).__name__))

    def _observe_after_apply(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun) -> None:
        """Register resources and create the default alert rules after a successful apply. Never fails the job."""
        if self._observability is None or job.action != RunAction.apply.value:
            return
        try:
            self._observability.after_apply(job_context(job), run, tenant_repo)
        except Exception as exc:  # noqa: BLE001 - observability setup must never fail the run
            logger.error("observability after apply failed: %s", self._redactor.scrub_text(type(exc).__name__))

    def _emit(self, job: Job, run: DeploymentRun, from_state: RunStatus, to_state: RunStatus) -> None:
        """One run-state transition event through the existing ``RunTelemetry`` (it never raises)."""
        self._run_telemetry.record_transition(job_context(job), run.id, run.project_id, run.environment_id,
                                              from_state.value, to_state.value)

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
            self._finish_cancelled(job, tenant_repo, run, logger, RunStatus.running)
            return
        if result.ok:
            outputs = self._redactor.scrub(result.outputs)
            tenant_repo.runs.transition(run.id, RunStatus.succeeded, outputs=outputs)
            self._outcome = "succeeded"
            self._emit(job, run, RunStatus.running, RunStatus.succeeded)
            self.queue.complete(job.id, JobStatus.succeeded)
            self._observe_after_apply(job, tenant_repo, run)
            return
        code = result.error_code or INTERNAL_ERROR
        if result.change_started and result.retryable:
            self._finish_needs_review(job, tenant_repo, run, logger, code)
            return
        if self.policy.should_retry(job.attempts, result.retryable, job.max_attempts):
            delay = self.policy.delay(job.attempts)
            logger.log("warning", f"attempt {job.attempts} failed with {code}; retrying", code=code,
                       attempt=job.attempts, delay_seconds=delay)
            self._outcome = "retried"
            self.queue.requeue(job.id, delay, error=code)
            return
        logger.log("error", f"run failed with {code}", code=code, attempts=job.attempts,
                   detail=self._redactor.scrub_text(result.message))
        tenant_repo.runs.transition(run.id, RunStatus.failed, error=code)
        self._outcome = "failed"
        self._emit(job, run, RunStatus.running, RunStatus.failed)
        self.queue.complete(job.id, JobStatus.failed, error=code)

    def _finish_needs_review(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun, logger: RunLogger,
                             code: str) -> None:
        """A retryable failure after apply or destroy started is never re-run: a person reviews the run."""
        logger.log("error", f"{job.action} failed with a retryable error after it started; needs review", code=code,
                   attempts=job.attempts)
        tenant_repo.runs.transition(run.id, RunStatus.interrupted)
        tenant_repo.runs.transition(run.id, RunStatus.needs_review)
        self._outcome = "needs_review"
        self._emit(job, run, RunStatus.running, RunStatus.interrupted)
        self._emit(job, run, RunStatus.interrupted, RunStatus.needs_review)
        self.queue.complete(job.id, JobStatus.needs_review, error=code)

    def _finish_cancelled(self, job: Job, tenant_repo: TenantRepository, run: DeploymentRun,
                          logger: RunLogger, from_state: RunStatus | None = None) -> None:
        logger.log("warning", "run cancelled")
        tenant_repo.runs.transition(run.id, RunStatus.cancelled)
        self._outcome = "cancelled"
        self._emit(job, run, from_state or run.status, RunStatus.cancelled)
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
