from __future__ import annotations

import pytest

from dpe_providers import default_registry
from dpe_providers.contract import CONTRACT_VERSION, Capability, ComponentType
from dpe_providers.registry import (
    DuplicateProviderError,
    ProviderRegistry,
    UnknownProviderError,
    UnsupportedContractVersionError,
)


class FakeAdapter:
    contract_version = CONTRACT_VERSION

    def __init__(self, provider_id: str, version: str = CONTRACT_VERSION) -> None:
        self.provider_id = provider_id
        self.contract_version = version

    def capabilities(self):
        return [Capability(ComponentType.streaming, frozenset({"managed"}))]


def test_duplicate_id_rejected():
    reg = ProviderRegistry()
    reg.register(FakeAdapter("x"))
    with pytest.raises(DuplicateProviderError, match="x"):
        reg.register(FakeAdapter("x"))


def test_unsupported_major_rejected():
    with pytest.raises(UnsupportedContractVersionError, match="2.0.0"):
        ProviderRegistry().register(FakeAdapter("x", "2.0.0"))


def test_minor_version_accepted():
    ProviderRegistry().register(FakeAdapter("x", "1.4.2"))


def test_get_unknown_names_id():
    with pytest.raises(UnknownProviderError, match="nope"):
        ProviderRegistry().get("nope")


def test_list_sorted_with_capabilities():
    reg = ProviderRegistry()
    reg.register(FakeAdapter("b"))
    reg.register(FakeAdapter("a"))
    infos = reg.list()
    assert [i.provider_id for i in infos] == ["a", "b"]
    assert infos[0].contract_version == CONTRACT_VERSION
    assert infos[0].capabilities == (Capability(ComponentType.streaming, frozenset({"managed"})),)


def test_default_registry_lists_aws():
    info = {i.provider_id: i for i in default_registry().list()}["aws"]
    assert info.capabilities
