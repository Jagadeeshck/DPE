"""Cloud identity check: which account do these job credentials belong to? (state-backend.md invariant 3)

The answer comes from the cloud itself (AWS: STS ``GetCallerIdentity``), never from the DPE records. Messages are
fixed text: provider text may echo identifiers or credentials.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol


class IdentityUnavailable(Exception):
    """The caller identity could not be determined."""


class IdentityUnsupported(Exception):
    """No identity check exists for this provider. Preflight skips the check."""


class IdentityVerifier(Protocol):
    def caller_account(self, provider_id: str, env: Mapping[str, str]) -> str: ...


def _default_client_factory(env: Mapping[str, str]) -> Any:
    import boto3  # imported on first use only
    return boto3.client(
        "sts", aws_access_key_id=env["AWS_ACCESS_KEY_ID"], aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"],
        aws_session_token=env.get("AWS_SESSION_TOKEN"), region_name=env.get("AWS_REGION"))


class AwsStsIdentityVerifier:
    """Calls ``get_caller_identity`` with the job's explicit credentials, never the ambient credential chain."""

    def __init__(self, client_factory: Callable[[Mapping[str, str]], Any] | None = None) -> None:
        self._client_factory = client_factory or _default_client_factory

    def caller_account(self, provider_id: str, env: Mapping[str, str]) -> str:
        if provider_id != "aws":
            raise IdentityUnsupported("no identity check for this provider")
        try:
            account = self._client_factory(env).get_caller_identity()["Account"]
        except Exception:
            raise IdentityUnavailable("the caller identity could not be determined") from None
        if not account:
            raise IdentityUnavailable("the caller identity could not be determined")
        return str(account)
