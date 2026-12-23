"""Connector provider: the catalog (registry) plus per-platform factories that build a connector from tenant config.

``ConnectorRegistry`` holds one instance per platform, which is enough for the catalog but not for execution,
because a Snowflake connector needs the tenant's account settings. The provider therefore keeps a factory per
platform. The default Snowflake factory has no client factory, so every platform call raises
``ConnectorUnavailable`` until deployment injects one. No code here calls a real platform.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from pydantic import ValidationError

from dpe.secrets import Redactor, SecretResolver as DpeSecretResolver
from dpe_connectors.contract import Connector
from dpe_connectors.models import ConnectorCapabilities, ConnectorInfo, ConnectorUnavailable, SecretValue
from dpe_connectors.registry import ConnectorRegistry
from dpe_connectors.snowflake import SnowflakeClient, SnowflakeConfig, SnowflakeConnector
from dpe_store.models import SecretRef

# Keys of the integration config that DPE reads itself. Everything else belongs to the connector.
DPE_CONFIG_KEYS = ("data_owner", "production")

ConnectorFactory = Callable[[dict[str, Any]], Connector]


class UnknownPlatform(KeyError):
    """No connector is registered for the platform."""


class InvalidIntegrationConfig(ValueError):
    """The connector rejected the integration config."""


def _no_client(_config: SnowflakeConfig, _secret: SecretValue) -> SnowflakeClient:
    raise ConnectorUnavailable("no Snowflake client is configured")


def connector_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """The part of an integration config that is handed to the connector."""
    return {k: v for k, v in config.items() if k not in DPE_CONFIG_KEYS}


def snowflake_factory(client_factory: Callable[[SnowflakeConfig, SecretValue], SnowflakeClient] = _no_client
                      ) -> ConnectorFactory:
    def build(config: dict[str, Any]) -> Connector:
        try:
            return SnowflakeConnector(SnowflakeConfig(**connector_config(config)), client_factory)
        except (ValidationError, TypeError) as exc:
            fields = ", ".join(sorted({".".join(str(x) for x in e["loc"]) for e in exc.errors()})
                               ) if isinstance(exc, ValidationError) else "config"
            raise InvalidIntegrationConfig(f"invalid connector config: {fields}") from None
    return build


class ConnectorProvider:
    def __init__(self, registry: ConnectorRegistry | None = None,
                 factories: Mapping[str, ConnectorFactory] | None = None) -> None:
        self.registry = registry or ConnectorRegistry()
        self._factories: dict[str, ConnectorFactory] = dict(factories or {})

    def add(self, connector: Connector, factory: ConnectorFactory) -> None:
        self.registry.register(connector)
        self._factories[connector.platform_id] = factory

    def known(self, platform_id: str) -> bool:
        return platform_id in self._factories

    def catalog(self) -> list[ConnectorInfo]:
        return self.registry.list()

    def capabilities(self, platform_id: str) -> ConnectorCapabilities:
        try:
            return self.registry.get(platform_id).capabilities()
        except KeyError:
            raise UnknownPlatform(platform_id) from None

    def _factory(self, platform_id: str) -> ConnectorFactory:
        factory = self._factories.get(platform_id)
        if factory is None:
            raise UnknownPlatform(platform_id)
        return factory

    def build(self, platform_id: str, config: Mapping[str, Any]) -> Connector:
        """A connector for one tenant, used to execute grants, revokes and sweeps. Only the worker calls this.
        Raises ``UnknownPlatform`` or ``InvalidIntegrationConfig``."""
        return self._factory(platform_id)(dict(config))

    def preview(self, platform_id: str, config: Mapping[str, Any]) -> Connector:
        """A connector for the pure ``plan_grant`` preview shown at submission. The API process uses this and
        ``validate_config``; it never executes anything on the platform and never resolves a secret."""
        return self._factory(platform_id)(dict(config))

    def validate_config(self, platform_id: str, config: Mapping[str, Any]) -> None:
        """Check an integration config without handing a connector to the caller."""
        self._factory(platform_id)(dict(config))


def default_provider() -> ConnectorProvider:
    provider = ConnectorProvider()
    catalog_entry = SnowflakeConnector(SnowflakeConfig(account="catalog", admin_user="catalog"), _no_client)
    provider.add(catalog_entry, snowflake_factory())
    return provider


class BoundSecretResolver:
    """Adapts ``dpe.secrets.SecretResolver`` to the connector resolver interface, bound to one tenant.

    Resolved values are registered in a private fork of the redactor, so error text built by the caller can be
    scrubbed with ``redactor`` without sharing state across jobs.
    """

    def __init__(self, resolver: DpeSecretResolver, tenant_id: str, redactor: Redactor) -> None:
        self._resolver = resolver
        self._tenant_id = tenant_id
        self.redactor = redactor.fork()

    def resolve(self, ref: SecretRef) -> SecretValue:
        value = self._resolver.resolve(ref, self._tenant_id)
        self.redactor.register(value)
        return SecretValue(value.reveal())
