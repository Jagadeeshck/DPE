from __future__ import annotations

import pytest

from access_fakes import BACKEND, PermissionTrackingClient, SecretBackendFake, integration_config, make_provider
from dpe.secrets import Redactor, SecretBackendUnavailable, SecretResolver, SecretScopeError
from dpe_api.access.connectors import (
    BoundSecretResolver,
    InvalidIntegrationConfig,
    UnknownPlatform,
    connector_config,
    default_provider,
)
from dpe_connectors.models import AccessMode, ConnectorUnavailable
from dpe_store.models import SecretRef

TENANT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


def _ref(scope: str = TENANT, name: str = "dpe/admin") -> SecretRef:
    return SecretRef(backend=BACKEND, name=name, scope=scope)


def test_default_catalog_lists_snowflake_and_builds_per_tenant_connectors() -> None:
    provider = default_provider()
    assert [c.platform_id for c in provider.catalog()] == ["snowflake"]
    assert provider.known("snowflake") and not provider.known("oracle")
    assert provider.capabilities("snowflake").access_modes == (AccessMode.read, AccessMode.write)
    a = provider.build("snowflake", integration_config())
    b = provider.build("snowflake", {**integration_config(), "account": "other-account"})
    assert a is not b and a.platform_id == "snowflake"


def test_dpe_keys_are_not_passed_to_the_connector() -> None:
    assert connector_config(integration_config(True, "someone")) == {
        "account": "acme-xy12345", "admin_user": "DPE_ADMIN", "auth_method": "key_pair"}
    provider = default_provider()
    provider.build("snowflake", integration_config(production=True, data_owner="someone"))


def test_unknown_platform_and_bad_config() -> None:
    provider = default_provider()
    with pytest.raises(UnknownPlatform):
        provider.build("oracle", {})
    with pytest.raises(UnknownPlatform):
        provider.capabilities("oracle")
    with pytest.raises(InvalidIntegrationConfig) as err:
        provider.build("snowflake", {"account": "x"})
    assert "admin_user" in str(err.value)
    with pytest.raises(InvalidIntegrationConfig):
        provider.build("snowflake", {"account": "x", "admin_user": "u", "surprise": 1})


def test_default_client_factory_raises_connector_unavailable() -> None:
    backend = SecretBackendFake()
    backend.add("dpe/admin")
    resolver = BoundSecretResolver(SecretResolver({BACKEND: backend}), TENANT, Redactor())
    connector = default_provider().build("snowflake", integration_config())
    with pytest.raises(ConnectorUnavailable):
        connector.verify(_ref(), resolver)


def test_unresolvable_secret_maps_to_connector_unavailable_without_the_value() -> None:
    client = PermissionTrackingClient()
    provider, _ = make_provider(client)
    resolver = BoundSecretResolver(SecretResolver({BACKEND: SecretBackendFake()}), TENANT, Redactor())
    connector = provider.build("snowflake", integration_config())
    with pytest.raises(ConnectorUnavailable):
        connector.verify(_ref(), resolver)
    assert client.executed == []


def test_secret_scope_mismatch_is_refused_and_no_client_is_opened() -> None:
    backend = SecretBackendFake()
    backend.add("dpe/admin")
    resolver = BoundSecretResolver(SecretResolver({BACKEND: backend}), TENANT, Redactor())
    with pytest.raises(SecretScopeError):
        resolver.resolve(_ref(scope=OTHER))
    client = PermissionTrackingClient()
    provider, _ = make_provider(client)
    connector = provider.build("snowflake", integration_config())
    with pytest.raises(ConnectorUnavailable):
        connector.verify(_ref(scope=OTHER), resolver)
    assert client.last_secret is None


def test_resolved_values_are_masked_by_the_forked_redactor_only() -> None:
    backend = SecretBackendFake()
    value = backend.add("dpe/admin")
    parent = Redactor()
    resolver = BoundSecretResolver(SecretResolver({BACKEND: backend}), TENANT, parent)
    secret = resolver.resolve(_ref())
    assert secret.reveal() == value and repr(secret) == "SecretValue(***)"
    assert value not in resolver.redactor.redact_text(f"failed with {value}")
    assert parent.redact_text(f"failed with {value}") == f"failed with {value}"


def test_env_backend_is_refused_outside_dev_mode() -> None:
    resolver = BoundSecretResolver(SecretResolver({}), TENANT, Redactor())
    with pytest.raises(SecretBackendUnavailable):
        resolver.resolve(SecretRef(backend="env", name="SNOWFLAKE_KEY", scope=TENANT))


def test_factory_over_a_fake_client_plans_and_applies_without_real_snowflake() -> None:
    client = PermissionTrackingClient()
    provider, _ = make_provider(client)
    backend = SecretBackendFake()
    value = backend.add("dpe/admin")
    resolver = BoundSecretResolver(SecretResolver({BACKEND: backend}), TENANT, Redactor())
    connector = provider.build("snowflake", integration_config())
    assert connector.verify(_ref(), resolver).ok
    assert client.last_secret == value
