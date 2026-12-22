"""The ``Connector`` protocol (docs/contracts/connector-contract.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from dpe_connectors.models import (
    AccessGrant,
    AccessRequest,
    ConnectorCapabilities,
    ConnectorCheck,
    GrantPlan,
    GrantResult,
    HealthStatus,
    SecretResolver,
    UsageEvent,
)
from dpe_store.models import SecretRef


@runtime_checkable
class Connector(Protocol):
    platform_id: str
    contract_version: str

    def capabilities(self) -> ConnectorCapabilities: ...

    def verify(self, admin_ref: SecretRef, resolver: SecretResolver) -> ConnectorCheck: ...

    def plan_grant(self, req: AccessRequest) -> GrantPlan: ...

    def apply_grant(self, plan: GrantPlan, admin_ref: SecretRef, resolver: SecretResolver) -> GrantResult: ...

    def revoke_grant(self, grant: AccessGrant, admin_ref: SecretRef, resolver: SecretResolver) -> None: ...

    def health(self, grant: AccessGrant) -> HealthStatus: ...

    def usage_telemetry(self, grant: AccessGrant, since: datetime) -> list[UsageEvent]: ...
