"""Property 22: the rendered OTel collector configuration is bound to one tenant."""
from __future__ import annotations

import re

import pytest
import yaml
from hypothesis import assume, example, given, settings, strategies as st

from dpe.tenancy import Role, TenantContext
from dpe_obs.collector import TEMPLATE_PATH, render_collector_config
from dpe_obs.query import InvalidTenantId

TENANT_IDS = st.from_regex(r"[a-z0-9][a-z0-9-]{7,40}", fullmatch=True)
IDENTIFIERS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,40}", fullmatch=True)
ENDPOINTS = st.builds(
    lambda scheme, host, port: f"{scheme}://{host}:{port}",
    st.sampled_from(["http", "https"]), st.from_regex(r"[a-z][a-z0-9.-]{0,30}", fullmatch=True),
    st.integers(min_value=1, max_value=65535),
)
TEMPLATE_TEXT = TEMPLATE_PATH.read_text(encoding="utf-8")


def _ctx(tenant_id: str) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, user_id="u1", role=Role.builder)


def _attributes(config: dict) -> dict[str, str]:
    return {a["key"]: a["value"] for a in config["processors"]["resource/dpe"]["attributes"]}


def _strings(node) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in _strings(k) + _strings(v)]
    if isinstance(node, list):
        return [s for v in node for s in _strings(v)]
    return []


# Feature: dpe-multitenant-platform, Property 22: Collector configuration is tenant-bound
@settings(max_examples=150)
@given(tenant=TENANT_IDS, other=TENANT_IDS, project=IDENTIFIERS, environment=IDENTIFIERS, component=IDENTIFIERS,
       endpoint=ENDPOINTS)
def test_collector_config_carries_exactly_the_given_identifiers(tenant, other, project, environment, component,
                                                                endpoint):
    assume(other != tenant)
    inputs = (tenant, project, environment, component, endpoint)
    assume(not any(other in value for value in inputs) and other not in TEMPLATE_TEXT)
    text = render_collector_config(_ctx(tenant), project, environment, component, endpoint)
    config = yaml.safe_load(text)
    assert _attributes(config) == {
        "dpe.tenant": tenant, "dpe.project": project, "dpe.environment": environment, "dpe.component": component,
    }
    exporter = config["exporters"]["otlphttp/dataobs"]
    assert exporter["endpoint"] == endpoint
    assert exporter["headers"]["X-DataObs-Tenant"] == tenant
    # Every pipeline stamps the attributes and exports to the DataObs backend only.
    for pipeline in config["service"]["pipelines"].values():
        assert pipeline["processors"] == ["resource/dpe"] and pipeline["exporters"] == ["otlphttp/dataobs"]
    # The tenant appears only where the contract puts it, and no other tenant id appears anywhere.
    assert text.count(tenant) >= 2
    assert other not in text
    assert [s for s in _strings(config) if s == other] == []


# Feature: dpe-multitenant-platform, Property 22: Collector configuration is tenant-bound
@settings(max_examples=100)
@given(tenant=TENANT_IDS, other=TENANT_IDS, project=IDENTIFIERS)
def test_collector_config_depends_on_the_context_tenant_only(tenant, other, project):
    assume(other != tenant)
    a = yaml.safe_load(render_collector_config(_ctx(tenant), project, "prod", "kafka", "https://otlp.example:4318"))
    b = yaml.safe_load(render_collector_config(_ctx(other), project, "prod", "kafka", "https://otlp.example:4318"))
    assert _attributes(a)["dpe.tenant"] == tenant and _attributes(b)["dpe.tenant"] == other
    assert a["exporters"]["otlphttp/dataobs"]["headers"]["X-DataObs-Tenant"] == tenant
    assert b["exporters"]["otlphttp/dataobs"]["headers"]["X-DataObs-Tenant"] == other


HOSTILE = st.text(alphabet=st.sampled_from(list("abz019-._ \n\r\"'{}:#*,")), max_size=12)


# Feature: dpe-multitenant-platform, Property 22: Collector configuration is tenant-bound
@settings(max_examples=300)
@given(tenant=HOSTILE, project=HOSTILE, environment=HOSTILE, component=HOSTILE)
@example(tenant="abc\n", project="p", environment="e", component="c")
@example(tenant="abc", project="p\n", environment="e", component="c")
@example(tenant="abc", project="p", environment="e\n", component="c")
@example(tenant="abc", project="p", environment="e", component="c\n")
def test_arbitrary_identifiers_are_rejected_or_rendered_verbatim(tenant, project, environment, component):
    """Hostile text can neither break out of the YAML nor widen the tenant binding."""
    try:
        text = render_collector_config(_ctx(tenant), project, environment, component, "https://otlp.example:4318")
    except (ValueError, InvalidTenantId):
        return
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", tenant)
    for value in (project, environment, component):
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value)
    config = yaml.safe_load(text)
    assert _attributes(config) == {
        "dpe.tenant": tenant, "dpe.project": project, "dpe.environment": environment, "dpe.component": component,
    }


@pytest.mark.parametrize("token_env", ["lower", "A B", "A\nB", "A-B", "", "1ABC"])
def test_token_must_be_an_environment_variable_name(token_env):
    with pytest.raises(ValueError):
        render_collector_config(_ctx("tenant-a"), "p", "e", "c", "https://otlp.example:4318", token_env=token_env)
