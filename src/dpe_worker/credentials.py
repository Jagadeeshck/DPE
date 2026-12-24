"""Credentials of one job: one role in one account (invariant 3). Resolved inside the job, never stored."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Mapping, Protocol

from dpe.secrets import SecretResolver
from dpe.tenancy import TenantContext
from dpe_store.models import TenantAccount
from dpe_store.protocol import TenantRepository

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_RESERVED_PREFIXES = ("TF_", "LD_", "DYLD_")
_RESERVED_NAMES = frozenset({"PATH", "HOME", "PYTHONPATH", "PYTHONSTARTUP"})


class CredentialAccountMismatch(Exception):
    """The role or credential points at a cloud account other than the registered one. Fixed message."""

    def __init__(self) -> None:
        super().__init__("account_mismatch: the credential configuration points at a different account than the "
                         "registered account")


class SecretUnavailableError(Exception):
    """A credential reference could not be resolved. Carries the reference name only, never a value."""

    def __init__(self, reference_name: str, reason: str = "could not be resolved") -> None:
        super().__init__(f"credentials for reference '{reference_name}' {reason}")
        self.reference_name = reference_name


@dataclass(frozen=True)
class JobCredentials:
    """Environment variables for the child process and the account they belong to. The values never print."""
    account_id: str
    env: Mapping[str, str] = field(default_factory=dict, repr=False)
    secret_keys: frozenset[str] = frozenset()

    def secret_values(self) -> list[str]:
        """Values to mask. When ``secret_keys`` is set only those keys count (a region is not a secret)."""
        if self.secret_keys:
            return [v for k, v in self.env.items() if k in self.secret_keys and v]
        return [v for v in self.env.values() if v]


class CredentialIssuer(Protocol):
    def issue(self, tenant_repo: TenantRepository, account: TenantAccount, resolver: SecretResolver,
              ctx: TenantContext, run_id: str | None = None,
              verification_id: str | None = None) -> JobCredentials: ...


class JsonEnvCredentialIssuer:
    """The account connection's ``SecretRef`` resolves to a JSON object of environment variables.

    Role assumption and federated issuers need cloud SDKs and plug in through ``CredentialIssuer``.
    """

    def issue(self, tenant_repo: TenantRepository, account: TenantAccount, resolver: SecretResolver,
              ctx: TenantContext, run_id: str | None = None,
              verification_id: str | None = None) -> JobCredentials:
        connection = tenant_repo.connections.get(account.connection_id)
        if connection is None:
            raise SecretUnavailableError(f"connection:{account.connection_id}", "has no connection")
        ref = connection.secret_ref
        try:
            raw = resolver.resolve(ref, ctx.tenant_id).reveal()
        except Exception:  # any resolver failure: the reason may echo provider text, so report the name only
            raise SecretUnavailableError(ref.name) from None
        try:
            payload = json.loads(raw)
        except ValueError:
            raise SecretUnavailableError(ref.name, "is not a JSON object") from None
        if not isinstance(payload, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and _ENV_NAME.fullmatch(k) and not _reserved(k)
                for k, v in payload.items()):
            raise SecretUnavailableError(ref.name, "is not a JSON object of environment variables")
        return JobCredentials(account_id=account.id, env=dict(payload))


def _reserved(name: str) -> bool:
    return name in _RESERVED_NAMES or name.startswith(_RESERVED_PREFIXES)
