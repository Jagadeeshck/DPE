"""Resource tagging (task 5.3)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS
from dpe_providers import default_registry
from dpe_providers.contract import RenderContext

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = default_registry()
PROVIDER_IDS = [info.provider_id for info in REGISTRY.list()]
TAG_KEYS = ("dpe_tenant", "dpe_project", "dpe_environment")
ids = st.from_regex(r"[a-z0-9][a-z0-9-]{0,30}", fullmatch=True)
regions = st.one_of(st.none(), st.sampled_from(["eu-west-1", "us-east-1", "europe-west1", "westeurope"]))


class _Blueprint:
    def __init__(self, components: list[dict]) -> None:
        self.components = components


@st.composite
def valid_blueprints(draw, provider_id: str):
    """One component per drawn capability, a declared mode, and optionally a name or a public flag."""
    capabilities = REGISTRY.get(provider_id).capabilities()
    chosen = draw(st.lists(st.sampled_from(capabilities), min_size=0, max_size=len(capabilities),
                           unique_by=lambda c: c.component.value))
    components = []
    for capability in chosen:
        component = {"type": capability.component.value, "mode": draw(st.sampled_from(sorted(capability.modes)))}
        if draw(st.booleans()):
            component["name"] = draw(ids)
        components.append(component)
    return _Blueprint(components)


# Feature: dpe-multitenant-platform, Property 14: Resource tagging
@PROPERTY_SETTINGS
@given(data=st.data(), provider_id=st.sampled_from(PROVIDER_IDS), tenant=ids, project=ids, environment=ids,
       region=regions)
def test_every_adapter_renders_the_three_tags_with_the_exact_values(data, provider_id, tenant, project, environment,
                                                                    region):
    blueprint = data.draw(valid_blueprints(provider_id))
    ctx = RenderContext(tenant_id=tenant, project_id=project, environment_id=environment, region=region)
    artifacts = REGISTRY.get(provider_id).render(blueprint, ctx)
    expected = {"dpe_tenant": tenant, "dpe_project": project, "dpe_environment": environment}
    assert artifacts.tags == expected
    assert tuple(sorted(artifacts.tags)) == tuple(sorted(TAG_KEYS))
    for key, value in expected.items():
        assert artifacts.tfvars[key] == value


# Feature: dpe-multitenant-platform, Property 14: Resource tagging
@PROPERTY_SETTINGS
@given(tenant=ids, project=ids, environment=ids, other=ids)
def test_tags_depend_only_on_the_identifiers(tenant, project, environment, other):
    """The same identifiers give the same tags for any blueprint; a different tenant gives a different tag."""
    for provider_id in PROVIDER_IDS:
        adapter = REGISTRY.get(provider_id)
        empty = adapter.render(_Blueprint([]), RenderContext(tenant, project, environment))
        full = adapter.render(_Blueprint([{"type": "object_storage", "mode": "managed"}]),
                              RenderContext(tenant, project, environment))
        assert empty.tags == full.tags
        moved = adapter.render(_Blueprint([]), RenderContext(other, project, environment))
        assert (moved.tags["dpe_tenant"] == tenant) == (other == tenant)


@pytest.mark.parametrize("provider_id", PROVIDER_IDS)
def test_every_terraform_file_with_resources_carries_the_tag_keys(provider_id):
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        from check_tf_tags import missing_tags
    finally:
        sys.path.pop(0)
    files = [p for p in (REPO_ROOT / "terraform" / provider_id).rglob("*.tf") if ".terraform" not in p.parts]
    assert files
    for path in files:
        assert missing_tags(path.read_text(encoding="utf-8")) == [], path
