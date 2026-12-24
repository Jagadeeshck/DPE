"""AWS credentials for one job: STS AssumeRole into the tenant's own account.

The connection holds the role ARN in its metadata and a reference to the ExternalId. The worker's own identity (its
default credential chain) is the base identity. ``assume_role`` is called once per ``issue`` call: once per job, plus
the storage client's own calls (state-backend checks and the pre-run lock), which reuse one set of credentials per
account for a short time. The temporary credentials live only in the job's environment or that short cache. No
message here carries a value, a role ARN or provider text.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from dpe.secrets import SecretResolver
from dpe.tenancy import TenantContext
from dpe_providers.aws.role_arn import role_arn_account, role_in_account
from dpe_store.models import TenantAccount
from dpe_store.protocol import TenantRepository
from dpe_worker.credentials import (
    CredentialAccountMismatch, CredentialIssuer, JobCredentials, SecretUnavailableError,
)

_SESSION_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9_+=,.@-]")
_REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-\d{1,2}\Z")
_MIN_SECONDS = 900
_SECRET_KEYS = frozenset({"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"})


def session_name(tenant_id: str, run_id: str | None, verification_id: str | None = None) -> str:
    """Role session name, 2 to 64 characters of ``[A-Za-z0-9_+=,.@-]``, naming the tenant and the run.

    Without a run, a verification names the tenant and the id of the record it verifies, so CloudTrail entries trace
    back to one verification: ``dpe-verify-<tenant12>-<verification_id12>``.
    """
    if run_id:
        base = f"dpe-{tenant_id[:12]}-{run_id[:12]}"
    elif verification_id:
        base = f"dpe-verify-{tenant_id[:12]}-{verification_id[:12]}"
    else:
        base = f"dpe-verify-{tenant_id[:12]}"
    return _SESSION_NAME_UNSAFE.sub("-", base)[:64]


def _default_sts_factory(region: str | None) -> Any:
    import boto3  # imported on first use only; the worker's default credential chain is the base identity
    return boto3.client("sts", region_name=region)


class AwsAssumeRoleCredentialIssuer:
    """Implements ``CredentialIssuer`` with STS AssumeRole and an ExternalId held as a secret reference."""

    def __init__(self, sts_factory: Callable[[str | None], Any] | None = None, default_seconds: int = 3600,
                 max_seconds: int = 3600) -> None:
        self._sts_factory = sts_factory or _default_sts_factory
        self._default_seconds = default_seconds
        self._max_seconds = max_seconds

    def issue(self, tenant_repo: TenantRepository, account: TenantAccount, resolver: SecretResolver,
              ctx: TenantContext, run_id: str | None = None,
              verification_id: str | None = None) -> JobCredentials:
        connection = tenant_repo.connections.get(account.connection_id)
        if connection is None:
            raise SecretUnavailableError(f"connection:{account.connection_id}", "has no connection")
        ref = connection.secret_ref
        metadata = connection.metadata
        account_of_role = role_arn_account(metadata.get("role_arn"))
        if account_of_role is None:
            raise SecretUnavailableError(ref.name, "has no valid role_arn in its connection metadata")
        if not role_in_account(metadata.get("role_arn"), account.external_id):
            raise CredentialAccountMismatch()
        region = metadata.get("region") or None
        if region is not None and not _REGION.fullmatch(region):
            raise SecretUnavailableError(ref.name, "has an invalid region in its connection metadata")
        requested = self._requested_seconds(metadata, ref.name)
        try:
            external_id = resolver.resolve(ref, ctx.tenant_id).reveal()
            try:
                client = self._sts_factory(region)
            except ImportError:
                raise SecretUnavailableError(ref.name, "needs boto3, which is not installed") from None
            seconds = max(_MIN_SECONDS, min(requested or self._default_seconds, self._max_seconds))
            response = client.assume_role(
                RoleArn=metadata["role_arn"], ExternalId=external_id,
                RoleSessionName=session_name(ctx.tenant_id, run_id, verification_id), DurationSeconds=seconds)
            granted = response["Credentials"]
            env = {"AWS_ACCESS_KEY_ID": str(granted["AccessKeyId"]),
                   "AWS_SECRET_ACCESS_KEY": str(granted["SecretAccessKey"]),
                   "AWS_SESSION_TOKEN": str(granted["SessionToken"]),
                   "AWS_EC2_METADATA_DISABLED": "true"}
        except SecretUnavailableError:
            raise
        except Exception:  # resolver, STS or response errors may echo provider text: report the reference name only
            raise SecretUnavailableError(ref.name) from None
        if region is not None:
            env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = region
        return JobCredentials(account_id=account.id, env=env, secret_keys=_SECRET_KEYS)

    @staticmethod
    def _requested_seconds(metadata: Mapping[str, str], ref_name: str) -> int | None:
        raw = metadata.get("session_seconds")
        if raw is None:
            return None
        if not raw.isdigit():
            raise SecretUnavailableError(ref_name, "has an invalid session_seconds in its connection metadata")
        return int(raw)


class ConnectionModeIssuer:
    """Picks the issuer by the connection's ``auth_mode`` metadata (default ``json_env``)."""

    def __init__(self, issuers: Mapping[str, CredentialIssuer], default: str = "json_env") -> None:
        self._issuers = dict(issuers)
        self._default = default

    def issue(self, tenant_repo: TenantRepository, account: TenantAccount, resolver: SecretResolver,
              ctx: TenantContext, run_id: str | None = None,
              verification_id: str | None = None) -> JobCredentials:
        connection = tenant_repo.connections.get(account.connection_id)
        if connection is None:
            raise SecretUnavailableError(f"connection:{account.connection_id}", "has no connection")
        issuer = self._issuers.get(connection.metadata.get("auth_mode", self._default))
        if issuer is None:
            raise SecretUnavailableError(connection.secret_ref.name, "has an unknown auth_mode")
        if verification_id is None:  # the run path: issuers written before verification ids keep working
            return issuer.issue(tenant_repo, account, resolver, ctx, run_id)
        return issuer.issue(tenant_repo, account, resolver, ctx, run_id, verification_id=verification_id)
