"""Job queue, isolated job runner and worker (docs/contracts/state-backend.md)."""
from __future__ import annotations

from dpe_worker.aws_credentials import AwsAssumeRoleCredentialIssuer, ConnectionModeIssuer
from dpe_worker.credentials import (
    CredentialAccountMismatch, CredentialIssuer, JobCredentials, JsonEnvCredentialIssuer, SecretUnavailableError,
)
from dpe_worker.identity import AwsStsIdentityVerifier, IdentityUnavailable, IdentityUnsupported, IdentityVerifier
from dpe_worker.logs import RunLogger, read_logs
from dpe_worker.models import (
    ACCOUNT_MISMATCH, SECRET_UNAVAILABLE, STATE_BACKEND_UNAVAILABLE, Job, JobResult, JobStatus, RetryPolicy,
    job_context,
)
from dpe_worker.preflight import PreflightFailure, PreflightOutcome, run_preflight
from dpe_worker.process import ProcessExecutor, ProcessResult, ProcessSpec, SubprocessExecutor
from dpe_worker.queue import InMemoryJobQueue, JobNotFoundError, JobQueue
from dpe_worker.service import cancel_run
from dpe_worker.terraform_runner import TerraformJobRunner, build_commands
from dpe_worker.worker import JobRunner, Worker

__all__ = [
    "ACCOUNT_MISMATCH", "AwsAssumeRoleCredentialIssuer", "AwsStsIdentityVerifier", "ConnectionModeIssuer",
    "CredentialAccountMismatch", "CredentialIssuer", "IdentityUnavailable", "IdentityUnsupported",
    "IdentityVerifier", "InMemoryJobQueue", "Job", "JobCredentials", "JobNotFoundError",
    "JobQueue", "JobResult", "JobRunner", "JobStatus", "JsonEnvCredentialIssuer", "PostgresJobQueue",
    "PreflightFailure", "PreflightOutcome", "ProcessExecutor", "ProcessResult", "ProcessSpec", "RetryPolicy",
    "RunLogger", "SECRET_UNAVAILABLE", "STATE_BACKEND_UNAVAILABLE", "ScheduledTasks", "SecretUnavailableError",
    "SubprocessExecutor",
    "TerraformJobRunner", "Worker", "build_commands", "cancel_run", "job_context", "read_logs", "run_preflight",
]


def __getattr__(name: str):
    # Loaded lazily so in-memory use does not require the PostgreSQL driver or the control plane package.
    if name == "PostgresJobQueue":
        from dpe_worker.queue_pg import PostgresJobQueue
        return PostgresJobQueue
    if name == "ScheduledTasks":
        from dpe_worker.scheduled import ScheduledTasks
        return ScheduledTasks
    raise AttributeError(name)
