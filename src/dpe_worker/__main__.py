"""``python -m dpe_worker``: the job worker process.
Reads its settings from environment variables (``dpe_worker.settings.WorkerSettings``), claims queued runs from the
PostgreSQL job queue and executes them with Terraform in an isolated work directory. It also settles ``pending``
connections, accounts and state backends (``VerificationTasks``). With ``--once`` it runs one verification tick,
drains the queue and exits. SIGINT and SIGTERM stop it between jobs. Output never carries an environment value.
"""
from __future__ import annotations
import argparse
import logging
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Mapping, Sequence

from dpe.secrets import (
    PLATFORM_FILE_BACKEND, TENANT_NAME_PREFIXES, AwsSecretsManagerBackend, PlatformFileSecretBackend, SecretResolver,
)
from dpe.tenancy import ActorType, Role, TenantContext
from dpe_obs.backend import validate_observability_settings
from dpe_providers import default_registry
from dpe_providers.registry import ProviderRegistry
from dpe_state import BackendDeps, ModePolicy, build_backend, tenant_is_poc
from dpe_state.aws_storage import AwsStorageClient
from dpe_store.models import StateBackendRecord, TenantAccount
from dpe_worker.aws_credentials import AwsAssumeRoleCredentialIssuer, ConnectionModeIssuer
from dpe_worker.credentials import JsonEnvCredentialIssuer
from dpe_worker.identity import AwsStsIdentityVerifier
from dpe_worker.process import ProcessExecutor, SubprocessExecutor
from dpe_worker.settings import MissingSettingError, SettingsError, WorkerSettings
from dpe_worker.terraform_runner import TerraformJobRunner
from dpe_worker.verification import CompositeTick, VerificationTasks
from dpe_worker.worker import Worker

logger = logging.getLogger("dpe_worker")
STORAGE_USER = "dpe-storage"
EXIT_USAGE = 2
CREDENTIAL_REUSE_SECONDS = 120.0


@dataclass
class WorkerParts:
    """The worker and the pieces a caller may drive or stop on their own."""
    worker: Worker
    queue: Any
    repository: Any
    resolver: SecretResolver
    verification: VerificationTasks
    scheduled: CompositeTick


def build_worker(settings: WorkerSettings, repository: Any = None, queue: Any = None, *,
                 sts_factory: Callable[[str | None], Any] | None = None,
                 identity_client_factory: Callable[[Mapping[str, str]], Any] | None = None,
                 storage_client_factory: Callable[[str, Mapping[str, str], "str | None"], Any] | None = None,
                 secrets_client_factory: Callable[[Mapping[str, str] | None], Any] | None = None,
                 secrets_sts_factory: Callable[[str | None], Any] | None = None,
                 registry: ProviderRegistry | None = None, executor: ProcessExecutor | None = None) -> WorkerParts:
    """Wire the worker. Without ``repository`` and ``queue`` it connects to PostgreSQL with ``database_url``.
    The factories default to boto3 clients (imported on first use) and exist so tests inject fakes."""
    if repository is None:
        from dpe_store.postgres import PostgresRepository
        repository = PostgresRepository(settings.database_url)
    if queue is None:
        from dpe_worker.queue_pg import PostgresJobQueue
        queue = PostgresJobQueue(repository)
    resolver = SecretResolver(
        {"aws-secretsmanager": AwsSecretsManagerBackend(
            region=settings.aws_secrets_region, client_factory=secrets_client_factory,
            reader_role_arn=settings.aws_secrets_reader_role_arn, sts_factory=secrets_sts_factory,
            allow_ambient=settings.dev_mode),
         PLATFORM_FILE_BACKEND: PlatformFileSecretBackend.from_env()},
        dev_mode=settings.dev_mode, name_prefixes=TENANT_NAME_PREFIXES)
    issuer = ConnectionModeIssuer({
        "aws_assume_role": AwsAssumeRoleCredentialIssuer(
            sts_factory, default_seconds=settings.aws_session_seconds, max_seconds=settings.aws_session_seconds),
        "json_env": JsonEnvCredentialIssuer(),
    })
    identity = AwsStsIdentityVerifier(identity_client_factory)

    credential_cache: dict[tuple[str, str], tuple[float, Mapping[str, str]]] = {}

    def credentials_for(account: TenantAccount) -> Mapping[str, str]:
        """Credentials for the storage client, issued like a job's: the account's tenant, no run. Reused for a short
        time, so one preflight makes one AssumeRole call and not one per storage operation."""
        tenant = repository.platform.tenants.get(account.tenant_id)
        if tenant is None:
            raise LookupError("unknown tenant")
        ctx = TenantContext(account.tenant_id, STORAGE_USER, Role.admin, tenant.status, ActorType.system)
        key = (account.tenant_id, account.id)
        cached = credential_cache.get(key)
        if cached is not None and cached[0] > time.monotonic():
            return cached[1]
        env = issuer.issue(repository.for_tenant(ctx), account, resolver, ctx, None, verification_id=account.id).env
        credential_cache[key] = (time.monotonic() + CREDENTIAL_REUSE_SECONDS, env)
        return env

    def poc_lookup(tenant_id: str) -> bool:
        tenant = repository.platform.tenants.get(tenant_id)
        return tenant is not None and tenant_is_poc(tenant)

    policy = ModePolicy(dev_mode=settings.dev_mode, poc_lookup=poc_lookup)
    registry = registry or default_registry()
    deps = BackendDeps(registry=registry, policy=policy,
                       storage=AwsStorageClient(credentials_for, storage_client_factory))

    def backend_factory(record: StateBackendRecord, account: TenantAccount):
        return build_backend(record, account, deps)

    verification = VerificationTasks(repository, registry, resolver, issuer, backend_factory, policy,
                                     interval=timedelta(seconds=settings.verify_interval_seconds))
    from dpe_worker.scheduled_main import governance_factory
    governance = governance_factory(repository, resolver)
    ticks: list[Any] = [verification]
    if settings.run_scheduled:
        from dpe_worker.scheduled_main import build_scheduled_tasks
        ticks.append(build_scheduled_tasks(repository, resolver, governance=governance, queue=queue))
    else:
        from dpe_worker.scheduled import GovernanceCatchUp
        ticks.append(GovernanceCatchUp(repository, governance))
    composite = CompositeTick(*ticks)
    from dpe_worker.nightshift import RunbookDispatchRunner
    # Runbook runs (Night_Shift) never reach Terraform: the wrapper hands them to a runbook executor.
    runner = RunbookDispatchRunner(repository, TerraformJobRunner(
        repository, registry, executor or SubprocessExecutor(), issuer, backend_factory, policy, queue,
        settings.work_root, terraform_bin=settings.terraform_bin, terraform_root=settings.terraform_root,
        identity_verifier=identity))
    worker = Worker(queue, repository, runner, worker_id=settings.worker_id, secrets=resolver, scheduled=composite,
                    idle_sleep=settings.poll_seconds, governance=governance,
                    observability=build_observability(resolver, repository, settings.dev_mode))
    return WorkerParts(worker, queue, repository, resolver, verification, composite)


def build_observability(resolver: SecretResolver, repository: Any, dev_mode: bool,
                        environ: Mapping[str, str] | None = None) -> Any:
    """The post-apply provisioner for the Elasticsearch backend, or ``None`` (with one warning) when the backend is
    not Elasticsearch, the Elasticsearch and Kibana URLs are not usable, or ``DPE_PUBLIC_URL`` is unset or not https
    (outside dev mode)."""
    from dpe_obs.backend import build_backend, observability_backend
    from dpe_obs.es_backend import ElasticsearchBackend
    from dpe_obs.post_apply import PUBLIC_URL_ENV, ObservabilityProvisioner
    env = os.environ if environ is None else environ
    if observability_backend(env) != "elasticsearch":
        return None
    public_url = env.get(PUBLIC_URL_ENV, "").strip()
    if not (public_url.startswith("https://") or (dev_mode and public_url.startswith("http://"))):
        logger.warning("%s is not set to an https URL; default alert rules will not be created after apply",
                       PUBLIC_URL_ENV)
        return None
    backend = build_backend(env, resources_for=lambda c: repository.for_tenant(c).platform_resources)
    if not isinstance(backend, ElasticsearchBackend):
        logger.warning("Elasticsearch and Kibana URLs are not set or not https; observability setup after apply "
                       "is off")
        return None
    return ObservabilityProvisioner(backend, resolver, env)


def _stop_on_signals(stop: threading.Event) -> Callable[[], None]:
    """Install SIGINT and SIGTERM handlers that set ``stop``. Returns a function that restores the old ones."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)}

    def restore() -> None:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return restore


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None,
         build: Callable[[WorkerSettings], WorkerParts] = build_worker) -> int:
    parser = argparse.ArgumentParser(prog="dpe_worker", description="DPE job worker")
    parser.add_argument("--once", action="store_true",
                        help="run one verification tick, drain the queue and exit")
    args = parser.parse_args(argv)
    try:
        settings = WorkerSettings.from_env(os.environ if env is None else env)
    except MissingSettingError as exc:
        print(f"dpe_worker: {exc.variable} is required", file=sys.stderr)
        return EXIT_USAGE
    except SettingsError as exc:
        print(f"dpe_worker: invalid setting {exc.variable}", file=sys.stderr)
        return EXIT_USAGE
    try:
        validate_observability_settings(os.environ if env is None else env)
    except ValueError as exc:
        print(f"dpe_worker: {exc}", file=sys.stderr)
        return EXIT_USAGE
    logging.basicConfig(level=logging.INFO)
    parts = build(settings)
    stop = threading.Event()
    restore = _stop_on_signals(stop)
    try:
        if args.once:
            parts.verification.tick()
            parts.worker.run_until_idle()
        else:
            parts.worker.run_forever(stop)
    finally:
        restore()
        dispose = getattr(parts.repository, "dispose", None)
        if dispose is not None:
            dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
