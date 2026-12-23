from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS
from dpe_api.blueprints import validate_blueprint
from dpe_providers import default_registry
from dpe_providers.base import PUBLIC_CAPABLE, _is_sensitive
from dpe_providers.contract import ComponentType

REGISTRY = default_registry()
PROVIDER_IDS = [info.provider_id for info in REGISTRY.list()]
FAULTS = ["unsupported_type", "unsupported_mode", "public_compute", "unknown_setting", "raw_password",
          "missing_type", "settings_not_object"]

setting_values = st.one_of(st.integers(min_value=0, max_value=10_000),
                           st.text("abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=12),
                           st.booleans())


@st.composite
def valid_component(draw: Any, adapter: Any, capability: Any) -> dict[str, Any]:
    ctype = capability.component
    component: dict[str, Any] = {"type": ctype.value, "mode": draw(st.sampled_from(sorted(capability.modes)))}
    names = sorted(n for n in adapter.allowed_settings.get(ctype, frozenset()) if not _is_sensitive(n))
    chosen = draw(st.lists(st.sampled_from(names), unique=True, max_size=len(names))) if names else []
    if chosen:
        component["settings"] = {name: draw(setting_values) for name in chosen}
    if ctype in PUBLIC_CAPABLE:
        component["public"] = draw(st.booleans())
    if draw(st.booleans()):
        component["name"] = draw(st.text("abcdefghij", min_size=1, max_size=8))
    return component


def _inject(fault: str, component: dict[str, Any], adapter: Any) -> dict[str, Any]:
    faulty = dict(component)
    if fault == "unsupported_type":
        faulty["type"] = "quantum_db"
    elif fault == "unsupported_mode":
        faulty["mode"] = "teleport"
    elif fault == "public_compute":
        compute_modes = sorted(c.modes for c in adapter.capabilities() if c.component == ComponentType.compute)[0]
        faulty.update({"type": "compute", "mode": sorted(compute_modes)[0], "public": True, "settings": {}})
    elif fault == "unknown_setting":
        faulty["settings"] = {**faulty.get("settings", {}), "zz_unknown_setting": 1}
    elif fault == "raw_password":
        faulty["settings"] = {**faulty.get("settings", {}), "password": "unit-test-not-a-real-password"}
    elif fault == "missing_type":
        del faulty["type"]
    elif fault == "settings_not_object":
        faulty["settings"] = ["not", "an", "object"]
    return faulty


@st.composite
def scenarios(draw: Any) -> tuple[str, list[dict[str, Any]], list[tuple[int, str]]]:
    provider_id = draw(st.sampled_from(PROVIDER_IDS))
    adapter = REGISTRY.get(provider_id)
    capabilities = draw(st.lists(st.sampled_from(adapter.capabilities()), min_size=1, unique_by=lambda c: c.component))
    components = [draw(valid_component(adapter, c)) for c in capabilities]
    k = draw(st.integers(min_value=1, max_value=min(4, len(components))))
    indexes = draw(st.lists(st.integers(min_value=0, max_value=len(components) - 1), min_size=k, max_size=k,
                            unique=True))
    injected = [(index, draw(st.sampled_from(FAULTS))) for index in indexes]
    return provider_id, components, injected


# Feature: dpe-multitenant-platform, Property 15: Blueprint validation reports all errors
@PROPERTY_SETTINGS
@given(scenario=scenarios())
def test_validation_reports_one_error_per_injected_fault(scenario: tuple) -> None:
    provider_id, components, injected = scenario
    adapter = REGISTRY.get(provider_id)
    assert validate_blueprint(components, {}, provider_id, REGISTRY) == []

    faulty = [dict(c) for c in components]
    for index, fault in injected:
        faulty[index] = _inject(fault, faulty[index], adapter)
    errors = validate_blueprint(faulty, {}, provider_id, REGISTRY)

    assert len(errors) >= len(injected)
    for index, fault in injected:
        at_index = [e for e in errors if e.index == index]
        assert at_index, f"no error for component {index} with fault {fault}"
        if fault == "unsupported_type":
            assert any("quantum_db" in e.message and provider_id in e.message for e in at_index)
        elif fault == "unsupported_mode":
            ctype = faulty[index]["type"]
            assert any("teleport" in e.message and ctype in e.message and provider_id in e.message for e in at_index)


# Independent faults in one component. Type-level faults (unsupported or missing type, settings that are not an
# object) stop the check of the component, so they are excluded here. The faults below act on different fields
# (mode, public, one distinct setting key each), so each one must yield its own error.
INDEPENDENT_FAULTS = ["unsupported_mode", "public_flag", "unknown_setting_a", "unknown_setting_b", "raw_password"]


@st.composite
def same_component_scenarios(draw: Any) -> tuple[str, dict[str, Any], list[str]]:
    provider_id = draw(st.sampled_from(PROVIDER_IDS))
    adapter = REGISTRY.get(provider_id)
    capability = draw(st.sampled_from(adapter.capabilities()))
    component = draw(valid_component(adapter, capability))
    faults = draw(st.lists(st.sampled_from(INDEPENDENT_FAULTS), min_size=2, max_size=5, unique=True))
    if "public_flag" in faults and capability.component in PUBLIC_CAPABLE:
        faults.remove("public_flag")
    if len(faults) < 2:
        faults = ["unsupported_mode", "raw_password"]
    return provider_id, component, faults


# Feature: dpe-multitenant-platform, Property 15: Blueprint validation reports all errors
@PROPERTY_SETTINGS
@given(scenario=same_component_scenarios())
def test_validation_reports_one_error_per_independent_fault_in_the_same_component(scenario: tuple) -> None:
    provider_id, component, faults = scenario
    faulty = dict(component)
    settings = dict(faulty.get("settings", {}))
    for fault in faults:
        if fault == "unsupported_mode":
            faulty["mode"] = "teleport"
        elif fault == "public_flag":
            faulty["public"] = True
        elif fault == "unknown_setting_a":
            settings["zz_unknown_setting_a"] = 1
        elif fault == "unknown_setting_b":
            settings["zz_unknown_setting_b"] = 1
        elif fault == "raw_password":
            settings["password"] = "unit-test-not-a-real-password"
    faulty["settings"] = settings
    errors = validate_blueprint([faulty], {}, provider_id, REGISTRY)
    assert len(errors) >= len(faults)
    messages = " | ".join(e.message for e in errors)
    expected = {"unsupported_mode": "teleport", "public_flag": "cannot be public",
                "unknown_setting_a": "zz_unknown_setting_a", "unknown_setting_b": "zz_unknown_setting_b",
                "raw_password": "password"}
    for fault in faults:
        assert expected[fault] in messages, f"no error for {fault}"
