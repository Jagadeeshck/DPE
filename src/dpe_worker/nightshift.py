"""Night_Shift in the worker processes (requirements 20.8 to 20.14).

Scheduled worker: ``NightShiftTasks`` builds one ``NightShiftScheduler`` per tenant on each tick, from the tenant's
``settings["night_shift"]`` and the shared repository. A runbook is never run there. ``RunbookJobQueue`` turns it into a
normal ``DeploymentRun`` plus ``Job`` after one use of a standing approval was consumed.

Job worker: ``RunbookDispatchRunner`` wraps the Terraform runner. A run that carries the ``runbook`` marker is
re-verified (tenant not suspended, standing approval spent, unexpired and in scope) and handed to a ``RunbookExecutor``.
It never reaches Terraform. No executor ships with DPE: without one the job fails with
``runbook_executor_unavailable``.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Callable, Mapping, Protocol

from zoneinfo import ZoneInfo

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import TenantContext, TenantStatus
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.registry import AgentRegistry
from dpe_agents.service import AgentService
from dpe_api.sre_dependencies import RepositoryProfileLookup, TenantAuditSink
from dpe_obs.sre.models import ResourceInfo, RunbookJob
from dpe_obs.sre.nightshift import NightShiftConfig, NightShiftScheduler
from dpe_obs.sre.persistent import RepositorySre
from dpe_obs.sre.runbooks import RunbookCatalog
from dpe_store.models import RunAction, RunStatus
from dpe_worker.models import Job, JobResult
from dpe_worker.queue import Clock, JobQueue, ensure_tenant_writable, utcnow

logger = logging.getLogger(__name__)

SETTINGS_KEY = "night_shift"
RUNBOOK_KEY = "runbook"
EXECUTOR_UNAVAILABLE = "runbook_executor_unavailable"
APPROVAL_INVALID = "standing_approval_invalid"
NOTIFICATION_EVENT = "incident.opened"


class RunbookJobQueue:
    """``WorkerQueue``: one run (action apply, incident id set, runbook marker in ``outputs``) and one normal job."""

    def __init__(self, repository: Any, queue: JobQueue) -> None:
        self._repository = repository
        self._queue = queue

    def enqueue_runbook(self, ctx: TenantContext, job: RunbookJob) -> str:
        ensure_tenant_writable(self._repository, ctx)
        tenant_repo = self._repository.for_tenant(ctx)
        blueprint = tenant_repo.blueprints.latest(job.environment_id)
        if blueprint is None:
            raise LookupError("environment has no blueprint")
        run = tenant_repo.runs.create(blueprint.id, RunAction.apply, incident_id=job.incident_id)
        if run is None:
            raise LookupError("run could not be created")
        marker = job.model_dump(mode="json", exclude={"tenant_id"})
        try:
            tenant_repo.runs.update(run.id, outputs={RUNBOOK_KEY: marker})
            return self._queue.enqueue(run.id, ctx).id
        except Exception:
            try:
                tenant_repo.runs.transition(run.id, RunStatus.cancelled, error="enqueue_failed")
            except Exception as exc:  # noqa: BLE001 - the original failure is the one to report
                logger.warning("runbook run cleanup failed (%s)", type(exc).__name__)
            raise


class RepositoryResourceLocator:
    """``ResourceLocator`` over the tenant's platform resources (by id, else by external id)."""

    def __init__(self, repository: Any) -> None:
        self._repository = repository

    def locate(self, ctx: TenantContext, resource_id: str) -> ResourceInfo | None:
        resources = self._repository.for_tenant(ctx).platform_resources
        found = resources.get(resource_id)
        if found is None:
            found = next((r for r in resources.list() if r.external_id == resource_id), None)
        if found is None or found.state != "active" or not found.environment_id:
            return None
        return ResourceInfo(environment_id=found.environment_id, resource_type=found.component_type)


class ChannelNotifier:
    """``Notifier`` over the tenant's notification channels (event ``incident.opened``, ``kind`` nightshift)."""

    def __init__(self, service: Any) -> None:
        self._service = service

    def notify(self, ctx: TenantContext, user_id: str, subject: str, body: str) -> None:
        payload = {"kind": "nightshift", "user_id": user_id, "subject": subject, "body": body}
        delivered = self._service.notify(ctx, NOTIFICATION_EVENT, payload)
        if not delivered:
            raise RuntimeError("no channel delivered")


class RunbookExecutor(Protocol):
    """Executes a verified runbook action. ``runbook`` is the marker stored on the run. No default exists."""

    def execute(self, ctx: TenantContext, run: Any, runbook: dict[str, Any]) -> JobResult: ...


class RunbookDispatchRunner:
    """Wraps the job runner: marked runs go to the executor after re-verification, all others to ``inner``."""

    def __init__(self, repository: Any, inner: Any, executor: RunbookExecutor | None = None,
                 clock: Clock = utcnow) -> None:
        self._repository = repository
        self._inner = inner
        self._executor = executor
        self._clock = clock

    def run(self, job: Job, ctx: TenantContext, secrets: SecretResolver) -> JobResult:
        run = self._repository.for_tenant(ctx).runs.get(job.run_id)
        marker = run.outputs.get(RUNBOOK_KEY) if run is not None else None
        if not isinstance(marker, dict):
            return self._inner.run(job, ctx, secrets)
        if not self._approval_valid(ctx, run, marker):
            return JobResult(False, APPROVAL_INVALID, False, message="standing approval is not valid for this run")
        if self._executor is None:
            return JobResult(False, EXECUTOR_UNAVAILABLE, False, message="no runbook executor is configured")
        result = self._executor.execute(ctx, run, dict(marker))
        if result.ok:
            return JobResult(True, outputs={RUNBOOK_KEY: marker, **result.outputs}, message=result.message)
        return result

    def _approval_valid(self, ctx: TenantContext, run: Any, marker: Mapping[str, Any]) -> bool:
        tenant = self._repository.platform.tenants.get(ctx.tenant_id)
        if tenant is None or tenant.status == TenantStatus.suspended:
            return False
        approval = RepositorySre(self._repository).for_tenant(ctx).standing_approvals.get(
            str(marker.get("standing_approval_id", "")))
        if approval is None or approval.uses < 1 or approval.expires_at <= self._clock():
            return False
        scope = approval.scope
        return (run.environment_id in scope.environment_ids
                and marker.get("runbook_id") in scope.runbook_ids
                and marker.get("resource_type") in scope.resource_types
                and marker.get("environment_id") == run.environment_id)


class UnavailableGateway:
    """Used without Elasticsearch: every metrics call fails, so triage falls back to escalation."""

    def metrics(self, ctx: TenantContext, query: Any) -> Any:
        raise RuntimeError("observability backend is not configured")


def parse_config(settings: Mapping[str, Any] | None) -> NightShiftConfig | None:
    """The tenant's Night_Shift config, or ``None`` when absent or not enabled. Invalid values raise."""
    raw = (settings or {}).get(SETTINGS_KEY)
    if not raw:
        return None
    config = NightShiftConfig.model_validate(raw)
    if not config.enabled:
        return None
    ZoneInfo(config.timezone)
    return config


class NightShiftTasks:
    """``tick(tenant, ctx, now)`` runs one tenant's scheduler. ``build`` returns its ``NightShiftScheduler``."""

    def __init__(self, build: Callable[[TenantContext, NightShiftConfig], NightShiftScheduler]) -> None:
        self._build = build

    def tick(self, tenant: Any, ctx: TenantContext, now: datetime) -> int:
        config = parse_config(getattr(tenant, "settings", None))
        if config is None:
            return 0
        return len(self._build(ctx, config).tick(now).triaged)


def build_nightshift(repository: Any, queue: JobQueue, notifications: Any, environ: Mapping[str, str] | None = None,
                     gateway: Any = None) -> NightShiftTasks:
    """Per-tenant collaborators over the shared repository. ``notifications`` is a ``NotificationService``.
    ``gateway`` (tests) replaces the Elasticsearch gateway."""
    from dpe_obs.backend import observability_backend
    from dpe_obs.es_http import build_clients, cached_version_status
    from dpe_obs.gateway import ElasticsearchGateway

    environ = os.environ if environ is None else environ
    if gateway is None:
        gateway = UnavailableGateway()
        clients = build_clients(environ) if observability_backend(environ) == "elasticsearch" else None
        if clients is not None:
            gateway = ElasticsearchGateway(clients[0], cached_version_status(environ))
    sre = RepositorySre(repository)
    worker_queue = RunbookJobQueue(repository, queue)
    locator = RepositoryResourceLocator(repository)
    notifier = ChannelNotifier(notifications)
    profiles = RepositoryProfileLookup(repository)

    def build(ctx: TenantContext, config: NightShiftConfig) -> NightShiftScheduler:
        registry = AgentRegistry()
        registry.register(IncidentAnalysisAgent())
        tenant_repo = repository.for_tenant(ctx)
        view = sre.for_tenant(ctx)
        return NightShiftScheduler(
            ctx=ctx, config=config, analyzer=AgentService(registry, repository, Redactor()),
            incidents=tenant_repo.incidents, gateway=gateway, runbooks=RunbookCatalog(list(view.runbooks.list())),
            profiles=profiles, locator=locator, worker_queue=worker_queue, notifier=notifier,
            audit=TenantAuditSink(tenant_repo), repo=view, triage=view.triage)

    return NightShiftTasks(build)


__all__ = ["NightShiftTasks", "RunbookDispatchRunner", "RunbookExecutor", "RunbookJobQueue",
           "RepositoryResourceLocator", "ChannelNotifier", "build_nightshift", "parse_config"]
