"""Property 46: connector registry round trip."""
from __future__ import annotations

import pytest
from hypothesis import example, given, settings, strategies as st

from dpe_connectors.models import AccessMode, AuthMethod, ConnectorCapabilities, ScopeType
from dpe_connectors.registry import ConnectorRegistry

PLATFORM_IDS = st.from_regex(r"[a-z][a-z0-9_-]{0,63}", fullmatch=True)
CONTRACT_VERSIONS = st.builds(lambda minor, patch: f"1.{minor}.{patch}", st.integers(0, 50), st.integers(0, 50))
MODES = st.lists(st.sampled_from(list(AccessMode)), unique=True, min_size=1, max_size=2).map(tuple)
SCOPES = st.lists(st.sampled_from(list(ScopeType)), unique=True, min_size=1, max_size=4).map(tuple)
AUTH = st.lists(st.sampled_from(list(AuthMethod)), unique=True, min_size=1, max_size=2).map(tuple)


class StubConnector:
    """A connector that satisfies the protocol. Registry behavior does not depend on what the methods do."""

    def __init__(self, platform_id: str, contract_version: str, capabilities: ConnectorCapabilities) -> None:
        self.platform_id = platform_id
        self.contract_version = contract_version
        self._capabilities = capabilities

    def capabilities(self) -> ConnectorCapabilities:
        return self._capabilities

    def verify(self, admin_ref, resolver): ...

    def plan_grant(self, req): ...

    def apply_grant(self, plan, admin_ref, resolver): ...

    def revoke_grant(self, grant, admin_ref, resolver): ...

    def health(self, grant): ...

    def usage_telemetry(self, grant, since): ...


CONNECTORS = st.builds(
    lambda pid, version, modes, scopes, auth: StubConnector(
        pid, version, ConnectorCapabilities(access_modes=modes, scope_types=scopes, auth_methods=auth)),
    PLATFORM_IDS, CONTRACT_VERSIONS, MODES, SCOPES, AUTH,
)
CONNECTOR_SETS = st.dictionaries(PLATFORM_IDS, CONNECTORS, max_size=8).map(
    lambda d: [StubConnector(pid, c.contract_version, c.capabilities()) for pid, c in d.items()]
)


# Feature: dpe-multitenant-platform, Property 46: Connector registry round trip
@settings(max_examples=200)
@given(connectors=CONNECTOR_SETS, order=st.randoms(use_true_random=False))
def test_get_returns_the_registered_connector_and_the_catalog_lists_exactly_the_registered_ones(connectors, order):
    registry = ConnectorRegistry()
    shuffled = list(connectors)
    order.shuffle(shuffled)
    for connector in shuffled:
        registry.register(connector)
    for connector in connectors:
        assert registry.get(connector.platform_id) is connector
    catalog = registry.list()
    assert [i.platform_id for i in catalog] == sorted(c.platform_id for c in connectors)
    by_id = {c.platform_id: c for c in connectors}
    for info in catalog:
        source = by_id[info.platform_id]
        assert info.contract_version == source.contract_version
        assert info.capabilities == source.capabilities()


# Feature: dpe-multitenant-platform, Property 46: Connector registry round trip
@settings(max_examples=100)
@given(connectors=CONNECTOR_SETS, unknown=PLATFORM_IDS)
def test_unknown_platform_is_not_found_and_does_not_appear_in_the_catalog(connectors, unknown):
    registry = ConnectorRegistry()
    for connector in connectors:
        registry.register(connector)
    if unknown not in {c.platform_id for c in connectors}:
        with pytest.raises(KeyError):
            registry.get(unknown)
        assert unknown not in [i.platform_id for i in registry.list()]


# Feature: dpe-multitenant-platform, Property 46: Connector registry round trip
@settings(max_examples=100)
@given(connectors=CONNECTOR_SETS.filter(bool), clash=CONNECTORS)
def test_a_duplicate_registration_is_refused_and_leaves_the_registry_unchanged(connectors, clash):
    registry = ConnectorRegistry()
    for connector in connectors:
        registry.register(connector)
    before = registry.list()
    duplicate = StubConnector(connectors[0].platform_id, clash.contract_version, clash.capabilities())
    with pytest.raises(ValueError):
        registry.register(duplicate)
    assert registry.get(connectors[0].platform_id) is connectors[0]
    assert registry.list() == before


# Feature: dpe-multitenant-platform, Property 46: Connector registry round trip
@settings(max_examples=200)
@given(platform_id=st.text(alphabet=st.sampled_from(list("abz09_-A \n\t./*")), max_size=70),
       major=st.integers(0, 3), connector=CONNECTORS)
@example(platform_id="snowflake\n", major=1, connector=StubConnector(
    "x", "1.0.0", ConnectorCapabilities(access_modes=(AccessMode.read,), scope_types=(ScopeType.table,),
                                        auth_methods=(AuthMethod.oauth,))))
def test_only_valid_ids_and_the_supported_contract_major_are_registered(platform_id, major, connector):
    registry = ConnectorRegistry()
    candidate = StubConnector(platform_id, f"{major}.0.0", connector.capabilities())
    valid = bool(platform_id) and platform_id[0].islower() and platform_id.isascii() and len(platform_id) <= 64 \
        and all(c.islower() or c.isdigit() or c in "_-" for c in platform_id)
    if valid and major == 1:
        registry.register(candidate)
        assert registry.get(platform_id) is candidate
        assert [i.platform_id for i in registry.list()] == [platform_id]
    else:
        with pytest.raises(ValueError):
            registry.register(candidate)
        assert registry.list() == []
