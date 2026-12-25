"""Process entry point for the scheduled worker tasks: access grants, revokes, sweeps and incident clearance.

Run it next to the API (``python -m dpe_worker.scheduled_main``) with ``DPE_DATABASE_URL`` set. This is the only
process that builds ``AccessService`` with the connector provider and the secret resolver (connector contract
invariant 4). Secret backends and the Snowflake client are injected by deployment through ``build_scheduled_tasks``.
"""
from __future__ import annotations
import logging
import os
import signal
import threading
from datetime import timedelta
from typing import Any, Callable

from dpe.db_settings import DatabaseSettingsError, resolve_database_url
from dpe.secrets import Redactor, SecretResolver, parse_dev_mode
from dpe.telemetry import init_telemetry
from dpe_api.access.connectors import ConnectorProvider, default_provider
from dpe_api.access.policy import DenyExternalWrite, ExternalWritePolicy
from dpe_api.access.service import AccessService
from dpe_api.governance.deps import build_governance_for_job
from dpe_obs.alerts import alert_source_from_environment
from dpe_obs.backend import observability_backend, validate_observability_settings
from dpe_obs.es_http import build_clients, cached_version_status
from dpe_obs.gateway import CircuitBreaker
from dpe_obs.sre.management import SreManager
from dpe_obs.sre.sync import SreSync
from dpe_api.incidents.notify import NoopSender, NotificationSender, NotificationService
from dpe_worker.queue import Clock, utcnow
from dpe_worker.settings import SettingsError, _flag
from dpe_worker.scheduled import DEFAULT_ALERT_POLL_INTERVAL, DEFAULT_INTERVAL, ScheduledTasks

logger = logging.getLogger(__name__)


def governance_factory(repository: Any, resolver: SecretResolver) -> Callable[[str], Any]:
    """``tenant_id -> GovernanceService`` for the worker and the scheduled worker (one Redactor per call)."""
    return lambda tenant_id: build_governance_for_job(repository, tenant_id, resolver, Redactor())


def sre_sync_from_environment(repository: Any, environ: Any = None) -> SreSync | None:
    """``SreSync`` on the Kibana named by the environment, or ``None`` when the backend is not ``elasticsearch`` or
    the URLs are unset or not https (outside dev mode). The worker retries failed Kibana syncs with it."""
    env = environ if environ is not None else os.environ
    if observability_backend(env) != "elasticsearch":
        return None
    clients = build_clients(env)
    if clients is None:
        return None
    manager = SreManager(clients[1], cached_version_status(env), CircuitBreaker())
    return SreSync(manager, lambda ctx: repository.for_tenant(ctx).sre)
def build_scheduled_tasks(repository: Any, resolver: SecretResolver | None = None,
                          provider: ConnectorProvider | None = None, write_policy: ExternalWritePolicy | None = None,
                          sender: NotificationSender | None = None, observation: Any = None, clock: Clock = utcnow,
                          interval: timedelta = DEFAULT_INTERVAL, alert_source: Any = None,
                          governance: Any = None, sre_sync: Any = None, nightshift: Any = None,
                          queue: Any = None, environ: Any = None) -> ScheduledTasks:
    """Wire ``AccessService`` (provider, resolver, redactor, write policy, notifier) into ``ScheduledTasks``.
    Night_Shift is added when ``DPE_NIGHTSHIFT_ENABLED`` is true (it needs ``queue``) or ``nightshift`` is given."""
    resolver = resolver or SecretResolver({}, dev_mode=parse_dev_mode())
    redactor = Redactor()
    notifier = NotificationService(repository, resolver, redactor, sender or NoopSender())
    service = AccessService(repository, provider or default_provider(), resolver, redactor,
                            write_policy or DenyExternalWrite(), notifier, clock)
    if alert_source is None:
        alert_source = alert_source_from_environment()
    if governance is None:
        governance = governance_factory(repository, resolver)
    if sre_sync is None:
        sre_sync = sre_sync_from_environment(repository)
    if nightshift is None and nightshift_enabled(environ):
        if queue is None:
            raise ValueError("DPE_NIGHTSHIFT_ENABLED needs a job queue")
        from dpe_worker.nightshift import build_nightshift
        nightshift = build_nightshift(repository, queue, notifier, environ)
    return ScheduledTasks(repository, service, observation, clock=clock, interval=interval, alert_source=alert_source,
                          alert_poll_interval=alert_poll_interval(), governance=governance, sre_sync=sre_sync,
                          nightshift=nightshift, nightshift_interval=nightshift_interval(environ))
def alert_poll_interval(environ: Any = None) -> timedelta:
    """``DPE_ALERT_POLL_SECONDS`` (default 300, minimum 30): interval of the Kibana alert catch-up poll."""
    raw = (environ if environ is not None else os.environ).get("DPE_ALERT_POLL_SECONDS", "").strip()
    try:
        seconds = int(raw) if raw else int(DEFAULT_ALERT_POLL_INTERVAL.total_seconds())
    except ValueError:
        raise ValueError("DPE_ALERT_POLL_SECONDS must be an integer") from None
    return timedelta(seconds=max(seconds, 30))


def nightshift_enabled(environ: Any = None) -> bool:
    """``DPE_NIGHTSHIFT_ENABLED`` (true or false, default false): run Night_Shift in the scheduled worker."""
    try:
        return _flag(environ if environ is not None else os.environ, "DPE_NIGHTSHIFT_ENABLED", False)
    except SettingsError:
        raise ValueError("DPE_NIGHTSHIFT_ENABLED must be true or false") from None


def nightshift_interval(environ: Any = None) -> timedelta:
    """``DPE_NIGHTSHIFT_TICK_SECONDS`` (default 60, minimum 10): how often Night_Shift runs."""
    raw = (environ if environ is not None else os.environ).get("DPE_NIGHTSHIFT_TICK_SECONDS", "").strip()
    try:
        seconds = int(raw) if raw else 60
    except ValueError:
        raise ValueError("DPE_NIGHTSHIFT_TICK_SECONDS must be an integer") from None
    return timedelta(seconds=max(seconds, 10))


def run_forever(tasks: ScheduledTasks, stop: threading.Event, poll_seconds: float = 1.0,
                on_error: Callable[[Exception], None] | None = None) -> None:
    """Tick until ``stop`` is set. A failed tick is logged by exception type only and the loop continues."""
    while not stop.is_set():
        try:
            tasks.maybe_tick()
        except Exception as exc:  # noqa: BLE001 - a broken tick must not end the process
            logger.error("scheduled tick failed: %s", type(exc).__name__)
            if on_error is not None:
                on_error(exc)
        stop.wait(poll_seconds)


def main() -> None:
    from dpe_store.postgres import PostgresRepository
    try:
        validate_observability_settings()
    except ValueError as exc:
        raise SystemExit(f"dpe_scheduled_worker: {exc}") from None

    try:
        url = resolve_database_url()
    except DatabaseSettingsError as exc:
        raise SystemExit(str(exc)) from None
    if not url:
        raise SystemExit("DPE_DATABASE_URL is required")
    init_telemetry("dpe-scheduled-worker")
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    from dpe_worker.queue_pg import PostgresJobQueue
    repository = PostgresRepository(url)
    try:
        tasks = build_scheduled_tasks(repository, queue=PostgresJobQueue(repository))
    except ValueError as exc:
        raise SystemExit(f"dpe_scheduled_worker: {exc}") from None
    run_forever(tasks, stop)


if __name__ == "__main__":
    main()
