"""Provider resolution and capability checking (task 5.2)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS
from dpe_api.blueprints import validate_blueprint
from dpe_providers import default_registry
from dpe_providers.contract import (
    CONTRACT_VERSION,
    Capability,
    ComponentSpec,
    ComponentType,
    RenderContext,
    ValidationError,
)
from dpe_providers.registry import (
    DuplicateProviderError,
    ProviderRegistry,
    UnknownProviderError,
    UnsupportedContractVersionError,
)

REGISTRY = default_registry()
PROVIDER_IDS = [info.provider_id for info in REGISTRY.list()]
TYPE_VALUES = [c.value for c in ComponentType]
text_ids = st.text(st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=24)


class StubAdapter:
    """A minimal adapter: it only has to carry an id and a compatible contract version."""

    def __init__(self, provider_id: str, version: str) -> None:
        self.provider_id = provider_id
        self.contract_version = version

    def capabilities(self) -> list[Capability]:
        return []


def test_the_shipped_registry_holds_aws_gcp_and_azure() -> None:
    assert sorted(PROVIDER_IDS) == ["aws", "azure", "gcp"]


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(provider_id=st.sampled_from(PROVIDER_IDS))
def test_get_returns_the_adapter_registered_for_the_id(provider_id):
    registry = default_registry()
    adapter = registry.get(provider_id)
    assert adapter.provider_id == provider_id
    assert registry.get(provider_id) is adapter
    assert [i.provider_id for i in registry.list() if i.provider_id == provider_id] == [provider_id]


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(provider_id=text_ids, minor=st.integers(0, 50), patch=st.integers(0, 50))
def test_register_then_get_returns_the_same_adapter(provider_id, minor, patch):
    major = CONTRACT_VERSION.split(".", 1)[0]
    registry = default_registry()
    adapter = StubAdapter(provider_id, f"{major}.{minor}.{patch}")
    if provider_id in PROVIDER_IDS:
        with pytest.raises(DuplicateProviderError):
            registry.register(adapter)
        assert registry.get(provider_id) is not adapter
        return
    registry.register(adapter)
    assert registry.get(provider_id) is adapter
    assert registry.get(provider_id) is registry.get(provider_id)
    for known in PROVIDER_IDS:  # the others are untouched
        assert registry.get(known).provider_id == known
    with pytest.raises(DuplicateProviderError):
        registry.register(StubAdapter(provider_id, CONTRACT_VERSION))
    assert registry.get(provider_id) is adapter


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(provider_id=text_ids, other_major=st.integers(2, 20))
def test_an_incompatible_contract_version_is_not_registered(provider_id, other_major):
    registry = ProviderRegistry()
    with pytest.raises(UnsupportedContractVersionError):
        registry.register(StubAdapter(provider_id, f"{other_major}.0.0"))
    with pytest.raises(UnknownProviderError):
        registry.get(provider_id)


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(provider_id=text_ids.filter(lambda p: p not in PROVIDER_IDS))
def test_unknown_provider_ids_raise(provider_id):
    with pytest.raises(UnknownProviderError):
        REGISTRY.get(provider_id)
    assert isinstance(UnknownProviderError("x"), KeyError)


unknown_types = text_ids.filter(lambda t: t not in TYPE_VALUES)


def _assert_names_both(errors: list[ValidationError], component: str, provider_id: str) -> None:
    assert errors, "expected a validation error"
    assert all(e.provider_id == provider_id for e in errors)
    assert any(component in e.message and provider_id in e.message for e in errors), errors


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(provider_id=st.sampled_from(PROVIDER_IDS), component=unknown_types, mode=text_ids)
def test_an_undeclared_component_fails_naming_component_and_provider(provider_id, component, mode):
    adapter = REGISTRY.get(provider_id)
    errors = adapter.validate(ComponentSpec(component_type=component, mode=mode))
    _assert_names_both(errors, component, provider_id)
    # The same error reaches the API validator and the render path.
    found = validate_blueprint([{"type": component, "mode": mode}], {}, provider_id, REGISTRY)
    assert any(component in e.message and provider_id in e.message for e in found)
    blueprint = type("Blueprint", (), {"components": [{"type": component, "mode": mode}]})()
    with pytest.raises(ValueError) as render_error:
        adapter.render(blueprint, RenderContext("tenant-1", "project-1", "env-1"))
    assert component in str(render_error.value) and provider_id in str(render_error.value)


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(data=st.data(), provider_id=st.sampled_from(PROVIDER_IDS))
def test_a_declared_component_with_an_undeclared_mode_fails_naming_both(data, provider_id):
    adapter = REGISTRY.get(provider_id)
    capability = data.draw(st.sampled_from(adapter.capabilities()))
    mode = data.draw(text_ids.filter(lambda m: m not in capability.modes))
    component = capability.component.value
    errors = adapter.validate(ComponentSpec(component_type=component, mode=mode))
    _assert_names_both(errors, component, provider_id)
    assert any(mode in e.message for e in errors)
    found = validate_blueprint([{"type": component, "mode": mode}], {}, provider_id, REGISTRY)
    assert any(component in e.message and provider_id in e.message for e in found)


# Feature: dpe-multitenant-platform, Property 13: Provider resolution and capability checking
@PROPERTY_SETTINGS
@given(data=st.data(), provider_id=st.sampled_from(PROVIDER_IDS))
def test_a_declared_component_and_mode_pass_validation(data, provider_id):
    adapter = REGISTRY.get(provider_id)
    capability = data.draw(st.sampled_from(adapter.capabilities()))
    mode = data.draw(st.sampled_from(sorted(capability.modes)))
    assert adapter.validate(ComponentSpec(component_type=capability.component.value, mode=mode)) == []
