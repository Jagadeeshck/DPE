"""Value types of the connector contract (docs/contracts/connector-contract.md, version 1.0.0)."""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dpe_store.models import SecretRef

CONTRACT_VERSION = "1.0.0"

_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}\Z")


class ConnectorError(Exception):
    """Failure with a stable machine code. Messages never contain secret values."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


class ConnectorUnavailable(ConnectorError):
    """The admin credential cannot be resolved or used. The request returns to Approved for retry."""

    def __init__(self, message: str = "") -> None:
        super().__init__("connector_unavailable", message)


class AccessMode(str, Enum):
    read = "read"
    write = "write"


class ScopeType(str, Enum):
    database = "database"
    schema_ = "schema"
    table = "table"
    warehouse = "warehouse"


class AuthMethod(str, Enum):
    key_pair = "key_pair"
    oauth = "oauth"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AccessScope(_Model):
    """Objects an access request covers. Identifiers are raw (unquoted) names."""

    databases: tuple[str, ...] = ()
    schemas: tuple[tuple[str, str], ...] = ()
    tables: tuple[tuple[str, str, str], ...] = ()
    warehouses: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _not_empty(self) -> "AccessScope":
        if not (self.databases or self.schemas or self.tables or self.warehouses):
            raise ValueError("access scope must name at least one object")
        return self


class AccessRequest(_Model):
    tenant_id: str
    request_id: str
    platform_id: str
    mode: AccessMode
    scope: AccessScope
    expires_at: datetime
    principal: str | None = Field(default=None, description="Tenant service identity that receives the role")

    @field_validator("tenant_id", "request_id")
    @classmethod
    def _id_chars(cls, value: str) -> str:
        # No underscore: it is the separator in DPE_<tenant>_<request>, which keeps role names injective.
        if not _ID_RE.match(value):
            raise ValueError("id must match [A-Za-z0-9-]{1,64}")
        return value


class AccessGrant(_Model):
    """A grant that exists on the platform. Holds the identifiers needed to revoke it."""

    tenant_id: str
    request_id: str
    platform_id: str
    mode: AccessMode
    scope: AccessScope
    role_name: str
    expires_at: datetime
    principal: str | None = None


class PlannedPrivilege(_Model):
    privilege: str
    object_type: str
    path: tuple[str, ...]


class GrantPlan(_Model):
    """Previewable plan. Contains no secret values."""

    tenant_id: str
    request_id: str
    platform_id: str
    mode: AccessMode
    role_name: str
    expires_at: datetime
    principal: str | None = None
    scope: AccessScope
    privileges: tuple[PlannedPrivilege, ...]
    statements: tuple[str, ...]


class GrantResult(_Model):
    grant: AccessGrant
    statements: tuple[str, ...]
    applied_at: datetime


class ConnectorCapabilities(_Model):
    access_modes: tuple[AccessMode, ...]
    scope_types: tuple[ScopeType, ...]
    auth_methods: tuple[AuthMethod, ...]


class ConnectorCheck(_Model):
    ok: bool
    detail: str = ""


class HealthState(str, Enum):
    healthy = "healthy"
    degraded = "degraded"
    unavailable = "unavailable"


class HealthStatus(_Model):
    state: HealthState
    detail: str = ""


class UsageEvent(_Model):
    tenant_id: str
    platform_id: str
    role_name: str
    event_id: str
    occurred_at: datetime
    user_name: str = ""
    action: str = ""
    status: str = ""
    duration_ms: int = 0


class ConnectorInfo(_Model):
    platform_id: str
    contract_version: str
    capabilities: ConnectorCapabilities


class SecretValue:
    """Resolved secret material. Never shows its value in repr or str."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "SecretValue(***)"

    __str__ = __repr__


class SecretResolver(Protocol):
    def resolve(self, ref: SecretRef) -> SecretValue: ...
