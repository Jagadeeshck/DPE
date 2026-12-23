"""Pre-run checks (state-backend.md invariants 2 and 3). No process is started here.

A failure ends the run before Terraform changes anything. Codes: ``account_mismatch``,
``state_backend_unavailable`` (retryable only when the backend is unreachable or the lock is held) and
``secret_unavailable``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import TenantContext
from dpe_providers.contract import RenderContext
from dpe_state import (
    BackendUnreachableError, LockUnavailableError, ModePolicy, StateBackend, StateBackendError,
)
from dpe_store.models import (
    ConnectionStatus, Environment, StateBackendRecord, StateBackendStatus, TenantAccount,
)
from dpe_store.protocol import TenantRepository
from dpe_worker.credentials import (
    CredentialAccountMismatch, CredentialIssuer, JobCredentials, SecretUnavailableError,
)
from dpe_worker.identity import IdentityUnsupported, IdentityVerifier
from dpe_worker.models import ACCOUNT_MISMATCH, SECRET_UNAVAILABLE, STATE_BACKEND_UNAVAILABLE, Job

BackendFactory = Callable[[StateBackendRecord, TenantAccount], StateBackend]


class PreflightFailure(Exception):
    """The run must not start. ``message`` never carries a secret value."""

    def __init__(self, code: str, retryable: bool, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.message = message


@dataclass(frozen=True)
class PreflightOutcome:
    environment: Environment
    account: TenantAccount
    backend_record: StateBackendRecord
    backend: StateBackend
    credentials: JobCredentials
    render_ctx: RenderContext


def run_preflight(job: Job, ctx: TenantContext, tenant_repo: TenantRepository, resolver: SecretResolver,
                  issuer: CredentialIssuer, backend_factory: BackendFactory,
                  mode_policy: ModePolicy, identity: IdentityVerifier | None = None) -> PreflightOutcome:
    run = tenant_repo.runs.get(job.run_id)
    if run is None:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, "run not found")
    environment = tenant_repo.environments.get(run.environment_id)
    if environment is None or environment.account_id is None:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, "the environment has no bound account")
    if job.account_id != environment.account_id:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, "the run's account is not the account bound to the environment")
    account = tenant_repo.accounts.get(environment.account_id)
    if account is None or account.status != ConnectionStatus.active:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, "the bound account is missing or not active")

    record = tenant_repo.state_backends.get_for_environment(environment.id)
    if record is None:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False, "the environment has no state backend")
    if record.status != StateBackendStatus.active:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False, f"the state backend is {record.status.value}")
    if record.account_id != environment.account_id:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False, "the state backend belongs to another account")
    if not mode_policy.allows(record.strategy, ctx.tenant_id):
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False,
                               f"state backend strategy '{record.strategy.value}' is not allowed in this mode")
    try:
        backend = backend_factory(record, account)
    except StateBackendError as exc:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False, Redactor().scrub_text(str(exc))) from None

    try:
        credentials = issuer.issue(tenant_repo, account, resolver, ctx, run_id=run.id)
    except CredentialAccountMismatch as exc:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, str(exc)) from None
    except SecretUnavailableError as exc:
        raise PreflightFailure(SECRET_UNAVAILABLE, False, str(exc)) from None
    except Exception as exc:  # the type only: an issuer error may echo provider text
        raise PreflightFailure(SECRET_UNAVAILABLE, False, f"credentials could not be issued ({type(exc).__name__})") \
            from None
    if credentials.account_id != environment.account_id:
        raise PreflightFailure(ACCOUNT_MISMATCH, False, "the issued credentials are for another account")
    if identity is not None:
        _check_identity(identity, account, credentials)

    cfg = record.config
    render_ctx = RenderContext(
        tenant_id=ctx.tenant_id, project_id=environment.project_id, environment_id=environment.id,
        region=environment.region or cfg.get("region"), run_id=run.id, state_bucket=cfg.get("bucket"),
        state_lock_table=cfg.get("lock_table"))
    _check_lock(backend, render_ctx)
    return PreflightOutcome(environment, account, record, backend, credentials, render_ctx)


def _check_identity(identity: IdentityVerifier, account: TenantAccount, credentials: JobCredentials) -> None:
    """The cloud must report the registered account for these credentials, before Terraform starts."""
    try:
        caller = identity.caller_account(account.provider_id, credentials.env)
    except IdentityUnsupported:
        return
    except Exception:  # the type is not reported: provider text may echo identifiers
        raise PreflightFailure(SECRET_UNAVAILABLE, False,
                               "the credentials could not be verified against the registered account") from None
    if caller != account.external_id:
        raise PreflightFailure(ACCOUNT_MISMATCH, False,
                               "the credentials belong to a different account than the registered account")


def _check_lock(backend: StateBackend, render_ctx: RenderContext) -> None:
    """Acquire and release the state lock once. Terraform takes its own lock during the run."""
    try:
        handle = backend.acquire_lock(render_ctx)
        release = getattr(backend, "release_lock", None)
        if release is not None:
            release(handle)
    except (LockUnavailableError, BackendUnreachableError) as exc:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, True, Redactor().scrub_text(str(exc))) from None
    except StateBackendError as exc:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, False, Redactor().scrub_text(str(exc))) from None
    except Exception as exc:
        raise PreflightFailure(STATE_BACKEND_UNAVAILABLE, True,
                               f"state backend could not be reached ({type(exc).__name__})") from None
