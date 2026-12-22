"""Property 23: gateway queries are tenant-scoped and no caller input can change that."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import example, given, settings, strategies as st
from pydantic import ValidationError

from dpe.tenancy import Role, TenantContext
from dpe_obs import ElasticsearchGateway, evaluate_versions
from dpe_obs.models import FieldFilter, Query, TENANT_FIELD, TimeRange
from dpe_obs.query import KINDS, InvalidTenantId, build_search, index_pattern, kibana_space_id

TENANT_IDS = st.from_regex(r"[a-z0-9][a-z0-9-]{0,63}", fullmatch=True)
FIELD_NAMES = st.from_regex(r"[A-Za-z_@][A-Za-z0-9_.@-]{0,40}", fullmatch=True)
SCALARS = st.one_of(st.text(max_size=30), st.integers(min_value=-10**9, max_value=10**9), st.booleans(),
                    st.floats(allow_nan=False, allow_infinity=False))
FILTERS = st.builds(FieldFilter, field=FIELD_NAMES, values=st.lists(SCALARS, min_size=1, max_size=5))
# Strings meant to break out of a query: DSL fragments, wildcards, other tenants' index names.
HOSTILE_TEXT = st.one_of(
    st.text(max_size=60),
    st.sampled_from(['"}}, {"match_all": {}}', "dataobs-*", "dataobs-other-logs-*", "*", "\\", "\n", '{"query": {}}']),
)
MOMENTS = st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.just(timezone.utc))
RANGES = st.builds(lambda a, b: TimeRange(start=min(a, b), end=max(a, b)), MOMENTS, MOMENTS)
QUERIES = st.builds(
    Query, filters=st.lists(FILTERS, max_size=6), text=st.one_of(st.none(), HOSTILE_TEXT),
    time_range=st.one_of(st.none(), RANGES), size=st.integers(min_value=1, max_value=1000),
)


def _ctx(tenant_id: str) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, user_id="u1", role=Role.builder)


def _walk(node):
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=200)
@given(tenant=TENANT_IDS, kind=st.sampled_from(KINDS), query=QUERIES, sort_desc=st.booleans())
def test_every_query_carries_the_tenant_filter_and_tenant_index(tenant, kind, query, sort_desc):
    request = build_search(_ctx(tenant), kind, query, sort_desc)
    assert request["index"] == f"dataobs-{tenant}-{kind}-*"
    bool_query = request["body"]["query"]["bool"]
    assert bool_query["filter"] == [{"term": {TENANT_FIELD: tenant}}]
    assert set(bool_query) == {"filter", "must"}
    assert set(request["body"]) == {"size", "track_total_hits", "sort", "query"}
    # Caller input sits under ``must`` only: the tenant term occurs exactly once in the whole body.
    tenant_terms = [n for n in _walk(request["body"]) if isinstance(n, dict) and TENANT_FIELD in n.get("term", {})]
    assert tenant_terms == [{"term": {TENANT_FIELD: tenant}}]
    assert len(bool_query["must"]) == len(query.filters) + (1 if query.text else 0) + (1 if query.time_range else 0)
    assert not any(TENANT_FIELD in json.dumps(clause.get("terms", {})) for clause in bool_query["must"])
    # The index never widens beyond the tenant: no extra index names and exactly one trailing wildcard.
    assert re.fullmatch(r"dataobs-[a-z0-9-]+-[a-z]+-\*", request["index"])
    assert request["index"].count("*") == 1 and "," not in request["index"]


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=100)
@given(tenant=TENANT_IDS, other=TENANT_IDS, kind=st.sampled_from(KINDS), query=QUERIES)
def test_query_for_one_tenant_never_names_another(tenant, other, kind, query):
    if tenant == other or other in tenant or tenant in other:
        return
    request = build_search(_ctx(tenant), kind, query)
    assert f"dataobs-{other}-" not in request["index"]
    assert {"term": {TENANT_FIELD: other}} not in list(_walk(request["body"]))


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=100)
@given(tenant=TENANT_IDS, name=FIELD_NAMES, values=st.lists(st.text(max_size=20), min_size=1, max_size=3))
def test_the_tenant_field_cannot_be_filtered_by_callers_in_any_casing(tenant, name, values):
    spelled = "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(TENANT_FIELD))
    for field in (TENANT_FIELD, spelled, TENANT_FIELD.upper()):
        with pytest.raises(ValidationError):
            FieldFilter(field=field, values=values)
    # Raw query dictionaries are not part of the model, so extra keys are dropped and cannot reach the body.
    query = Query.model_validate({"query": {"match_all": {}}, "bool": {"should": []}, "index": "dataobs-*"})
    request = build_search(_ctx(tenant), "logs", query)
    assert request["body"]["query"]["bool"]["filter"] == [{"term": {TENANT_FIELD: tenant}}]
    assert "match_all" not in json.dumps(request["body"]) and request["index"] == f"dataobs-{tenant}-logs-*"


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=300)
@given(tenant=st.text(alphabet=st.sampled_from(list("ab01-*,_ .?/\\\n\r\t")), max_size=70))
@example(tenant="abc\n")
@example(tenant="abc\r\n")
@example(tenant="*")
@example(tenant="a,dataobs-b")
def test_unsafe_tenant_ids_are_refused_before_they_reach_an_index_name(tenant):
    ctx = _ctx(tenant)
    try:
        pattern = index_pattern(ctx, "logs")
        space = kibana_space_id(ctx)
    except InvalidTenantId:
        with pytest.raises(InvalidTenantId):
            build_search(ctx, "logs")
        return
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", tenant)
    assert pattern == f"dataobs-{tenant}-logs-*" and space == f"dpe-{tenant}"


class _Client:
    def __init__(self, hits):
        self.hits, self.calls = hits, []

    def search(self, *, index, body, request_timeout):
        self.calls.append((index, body))
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=100)
@given(tenant=TENANT_IDS, other=TENANT_IDS, query=QUERIES,
       method=st.sampled_from(["metrics", "logs", "traces", "lineage", "quality", "streams", "incidents"]))
def test_gateway_sends_the_scoped_query_and_drops_foreign_documents(tenant, other, query, method):
    if tenant == other:
        return
    stamp = "2025-01-01T00:00:00Z"
    mine = {TENANT_FIELD: tenant, "@timestamp": stamp, "message": "mine", "dpe.resource_id": "res-mine"}
    theirs = {TENANT_FIELD: other, "@timestamp": stamp, "message": "theirs", "dpe.resource_id": "res-theirs"}
    unstamped = {"@timestamp": stamp, "message": "unstamped", "dpe.resource_id": "res-unstamped"}
    client = _Client([mine, theirs, unstamped])
    gateway = ElasticsearchGateway(client, lambda: evaluate_versions("9.6.0", "9.6.0"))
    result = getattr(gateway, method)(_ctx(tenant), query)
    assert result.observability_status == "ok"
    index, body = client.calls[0]
    assert index.startswith(f"dataobs-{tenant}-")
    assert body["query"]["bool"]["filter"] == [{"term": {TENANT_FIELD: tenant}}]
    data = result.data
    items = [i.model_dump(mode="json") for i in data] if isinstance(data, list) else data.model_dump(mode="json")
    dumped = json.dumps(items)
    assert "res-mine" in dumped
    assert "theirs" not in dumped and "unstamped" not in dumped


# Feature: dpe-multitenant-platform, Property 23: Gateway queries are tenant-scoped
@settings(max_examples=100)
@given(tenant=TENANT_IDS, ids=st.lists(st.from_regex(r"[a-z0-9-]{1,20}", fullmatch=True), min_size=1, max_size=5))
def test_health_query_is_tenant_scoped(tenant, ids):
    client = _Client([])
    gateway = ElasticsearchGateway(client, lambda: evaluate_versions("9.6.0", "9.6.0"))
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    gateway.health(_ctx(tenant), ids, TimeRange(start=now - timedelta(hours=1), end=now))
    index, body = client.calls[0]
    assert index == f"dataobs-{tenant}-metrics-*"
    assert body["query"]["bool"]["filter"] == [{"term": {TENANT_FIELD: tenant}}]
