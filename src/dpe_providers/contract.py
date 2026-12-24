"""Provider contract types (docs/contracts/provider-contract.md, version 1.0.0).

``Blueprint`` is duck-typed: any object with a ``components`` list of dicts works, including
``dpe_store.models.Blueprint``. Nothing here performs I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol, runtime_checkable

CONTRACT_VERSION = "1.0.0"


class ComponentType(str, Enum):
    streaming = "streaming"
    rdbms = "rdbms"
    search = "search"
    object_storage = "object_storage"
    compute = "compute"
    observability = "observability"


@dataclass(frozen=True)
class Capability:
    component: ComponentType
    modes: frozenset[str]  # e.g. {"managed", "self_managed", "serverless"}


@dataclass(frozen=True)
class ComponentSpec:
    """One Blueprint component. ``component_type`` stays a plain string so unknown types can be reported."""

    component_type: str
    mode: str
    settings: Mapping[str, Any] = field(default_factory=dict)
    public: bool = False
    name: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ComponentSpec":
        raw_type = data.get("type", data.get("component_type", ""))
        raw_type = raw_type.value if isinstance(raw_type, Enum) else raw_type
        settings = data.get("settings", {})
        return cls(
            component_type=str(raw_type),
            mode=str(data.get("mode", "managed")),
            settings=settings if isinstance(settings, Mapping) else {"__invalid__": settings},
            public=data.get("public", False) is True,
            name=data.get("name") if isinstance(data.get("name"), str) else None,
        )


@dataclass(frozen=True)
class ValidationError:
    provider_id: str
    component: str
    message: str
    field: str | None = None


@dataclass(frozen=True)
class RenderContext:
    """Required: tenant_id, project_id, environment_id. The rest is non-secret placement data."""

    tenant_id: str
    project_id: str
    environment_id: str
    region: str | None = None
    run_id: str | None = None
    state_bucket: str | None = None  # S3/GCS bucket or Azure storage account holding state
    state_lock_table: str | None = None  # DynamoDB table (AWS) or Azure container


@dataclass(frozen=True)
class RenderedArtifacts:
    tfvars: dict[str, Any]
    module_path: str
    config_management: dict[str, Any]
    tags: dict[str, str]


@dataclass(frozen=True)
class ConnectionRef:
    """Non-secret connection metadata. Secret parts are SecretRef-like objects resolved via the resolver."""

    provider_id: str
    tenant_id: str
    account_id: str
    role: str | None = None  # role ARN, service account email or client id
    region: str | None = None
    external_id_ref: Any | None = None


@dataclass(frozen=True)
class ConnectionCheck:
    ok: bool
    message: str
    account_id: str | None = None


@runtime_checkable
class SecretResolver(Protocol):
    def resolve(self, ref: Any, tenant_id: str) -> str:
        """Return the secret value for ``ref``. Refuses a ref whose scope differs from ``tenant_id``."""


@dataclass(frozen=True)
class ProviderInfo:
    provider_id: str
    contract_version: str
    capabilities: tuple[Capability, ...]
    validated: bool = False  # True only after the adapter was validated on a real account (contract 1.1.0)


class ProviderAdapter(Protocol):
    provider_id: str
    contract_version: str

    def capabilities(self) -> list[Capability]: ...

    def validate(self, component: ComponentSpec) -> list[ValidationError]: ...

    def render(self, blueprint: Any, ctx: RenderContext) -> RenderedArtifacts: ...

    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck: ...

    def backend_config(self, ctx: RenderContext) -> dict: ...
