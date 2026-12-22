from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import yaml
from hypothesis import given, settings, strategies as st
from pydantic import ValidationError

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_obs import CircuitBreaker, ElasticsearchGateway, Observation, derive_health, evaluate_versions
from dpe_obs.collector import render_collector_config
from dpe_obs.dedicated import observability_component
from dpe_obs.models import FieldFilter, Query, TimeRange
from dpe_obs.monitors import load_catalog, render_default_monitors
from dpe_obs.optout import opt_out_of_observability
from dpe_obs.query import InvalidTenantId, build_search
from dpe_obs.registration import DataObsRegistrationClient, ResourceRegistration
from dpe_obs.telemetry import RunTelemetry
from dpe_obs.version import detect_versions

NOW = datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)
TENANT_A = "aaaaaaaa-0000-4000-8000-000000000001"
TENANT_B = "bbbbbbbb-0000-4000-8000-000000000002"


def ctx(tenant: str = TENANT_A, role: Role = Role.builder, status: TenantStatus = TenantStatus.active):
    return TenantContext(tenant_id=tenant, user_id="u1", role=role, tenant_status=status)


class FakeES:
    def __init__(self, hits=None, error: Exception | None = None):
        self.hits, self.error, self.calls = hits or [], error, []

    def search(self, *, index, body, request_timeout):
        self.calls.append({"index": index, "body": body, "timeout": request_timeout})
        if self.error:
            raise self.error
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}


OK = evaluate_versions("9.6.0", "9.6.1")


def gateway(client, status=OK, breaker=None):
    return ElasticsearchGateway(client, lambda: status, breaker=breaker, clock=lambda: NOW)


# --- tenant filter ---------------------------------------------------------------------------------------------
SAFE = st.text(alphabet="abcdefghijklmnopqrstuvwxyz._", min_size=1, max_size=20).filter(lambda s: s[0] != "_")
VALUES = st.lists(st.one_of(st.text(max_size=20), st.integers(), st.booleans()), min_size=1, max_size=5)


@settings(max_examples=100)
@given(fields=st.lists(st.tuples(SAFE, VALUES), max_size=5), text=st.one_of(st.none(), st.text(max_size=50)))
def test_no_caller_input_removes_tenant_filter(fields, text):
    filters = []
    for name, values in fields:
        try:
            filters.append(FieldFilter(field=name, values=values))
        except ValidationError:
            pass  # the tenant field itself is refused
    req = build_search(ctx(), "logs", Query(filters=filters, text=text))
    bool_q = req["body"]["query"]["bool"]
    assert bool_q["filter"] == [{"term": {"dpe.tenant": TENANT_A}}]
    assert req["index"] == f"dataobs-{TENANT_A}-logs-*"
    assert set(bool_q) == {"filter", "must"}


def test_caller_cannot_filter_on_tenant_field_or_pass_raw_query():
    with pytest.raises(ValidationError):
        FieldFilter(field="dpe.tenant", values=[TENANT_B])
    with pytest.raises(ValidationError):
        FieldFilter(field="DPE.Tenant", values=[TENANT_B])
    with pytest.raises(ValidationError):
        FieldFilter(field='x"}}', values=["a"])
    q = Query.model_validate({"query": {"match_all": {}}, "filters": []})
    assert "query" not in q.model_dump()


@pytest.mark.parametrize("bad", ["*", "a*", "a,b", "../x", "A-B", "", "a b"])
def test_invalid_tenant_id_rejected(bad):
    with pytest.raises(InvalidTenantId):
        build_search(ctx(bad), "logs")


def test_hits_from_other_tenant_are_dropped():
    client = FakeES(hits=[{"dpe.tenant": TENANT_A, "message": "mine"}, {"dpe.tenant": TENANT_B, "message": "theirs"},
                          {"message": "unstamped"}])
    result = gateway(client).logs(ctx(), Query())
    assert [i["message"] for i in result.data.items] == ["mine"]
    assert client.calls[0]["timeout"] == 5.0


# --- degraded / breaker / version -----------------------------------------------------------------------------
def test_backend_failure_returns_degraded_and_opens_breaker():
    t = [0.0]
    client = FakeES(error=TimeoutError("password=hunter2 timed out"))
    br = CircuitBreaker(failure_threshold=2, reset_seconds=10, clock=lambda: t[0])
    gw = gateway(client, breaker=br)
    for _ in range(2):
        r = gw.metrics(ctx(), Query())
        assert r.observability_status == "degraded" and r.data is None
    assert br.is_open
    gw.metrics(ctx(), Query())
    assert len(client.calls) == 2  # open breaker short-circuits
    t[0] = 11.0
    client.error = None
    assert gw.metrics(ctx(), Query()).observability_status == "ok"
    assert not br.is_open


def test_unsupported_version_blocks_queries():
    client = FakeES()
    gw = gateway(client, status=evaluate_versions("9.5.3", "9.6.0"))
    r = gw.logs(ctx(), Query())
    assert r.observability_status == "unsupported_version" and r.data is None and client.calls == []


@pytest.mark.parametrize("es,kb,ok", [
    ("9.6.0", "9.6.0", True), ("9.10.1", "9.6.2", True), ("10.0.0", "10.0.0", True), ("9.6.0-SNAPSHOT", "9.7.0", True),
    ("9.5.9", "9.6.0", False), ("9.6.0", "8.17.0", False), ("8.19.0", "8.19.0", False), ("bogus", "9.6.0", False),
    (None, "9.6.0", False),
])
def test_version_gate(es, kb, ok):
    status = evaluate_versions(es, kb)
    assert (status.status == "ok") is ok
    if not ok:
        assert status.status == "unsupported_version"
        assert not any(status.feature_enabled(f) for f in ("alerting", "ml", "slo", "cases"))


def test_detect_versions():
    v96 = {"version": {"number": "9.6.0"}}
    assert detect_versions(lambda: v96, lambda: v96).status == "ok"
    assert detect_versions(lambda: {"version": {"number": "9.4.0"}}, lambda: {"version": {"number": "9.6.0"}}
                           ).status == "unsupported_version"

    def boom():
        raise ConnectionError("down")

    assert detect_versions(boom, boom).status == "degraded"


# --- health ------------------------------------------------------------------------------------------------------
def obs(age_min: float, level="ok"):
    return Observation(source="otel", metric="up", observed_at=NOW - timedelta(minutes=age_min), value=1, level=level)


def test_no_observations_is_unknown():
    h = derive_health([], NOW, timedelta(minutes=5))
    assert h.state == "unknown" and h.evidence == []


def test_stale_only_is_unknown_with_evidence():
    h = derive_health([obs(30)], NOW, timedelta(minutes=5))
    assert h.state == "unknown" and len(h.evidence) == 1 and h.evidence[0].metric == "up"


def test_future_observation_is_not_fresh():
    assert derive_health([obs(-10)], NOW, timedelta(minutes=5)).state == "unknown"


def test_health_levels_and_evidence():
    s = timedelta(minutes=5)
    assert derive_health([obs(1)], NOW, s).state == "healthy"
    assert derive_health([obs(1), obs(2, "warn")], NOW, s).state == "degraded"
    h = derive_health([obs(1, "critical"), obs(2, "warn"), obs(60)], NOW, s)
    assert h.state == "unhealthy" and len(h.evidence) == 2 and h.evidence[0].source == "otel"


@settings(max_examples=100)
@given(ages=st.lists(st.floats(min_value=5.01, max_value=10000), max_size=10),
       levels=st.lists(st.sampled_from(["ok", "warn", "critical"]), min_size=10, max_size=10))
def test_never_healthy_without_fresh_evidence(ages, levels):
    observations = [obs(a, levels[i]) for i, a in enumerate(ages)]
    assert derive_health(observations, NOW, timedelta(minutes=5)).state == "unknown"


def test_gateway_health_per_resource():
    docs = [
        {"dpe.tenant": TENANT_A, "dpe.resource_id": "r1", "@timestamp": (NOW - timedelta(minutes=1)).isoformat(),
         "metric": "up", "value": 1, "level": "ok"},
        {"dpe.tenant": TENANT_A, "dpe.resource_id": "r2", "@timestamp": (NOW - timedelta(hours=3)).isoformat(),
         "metric": "up", "value": 1},
    ]
    client = FakeES(hits=docs)
    r = gateway(client).health(ctx(), ["r1", "r2", "r3"], TimeRange(start=NOW - timedelta(hours=4), end=NOW))
    assert {h.resource_id: h.state for h in r.data} == {"r1": "healthy", "r2": "unknown", "r3": "unknown"}
    must = client.calls[0]["body"]["query"]["bool"]["must"]
    assert {"terms": {"dpe.resource_id": ["r1", "r2", "r3"]}} in must


def test_health_degraded_gives_unknown_not_error():
    r = gateway(FakeES(error=RuntimeError("x"))).health(ctx(), ["r1"], TimeRange(start=NOW, end=NOW))
    assert r.observability_status == "degraded"


# --- collector / monitors / registration ------------------------------------------------------------------------
def test_collector_config_has_tenant_attribution_and_no_secret():
    text = render_collector_config(ctx(), "orders", "prod", "streaming", "https://dataobs.example.invalid:4318")
    cfg = yaml.safe_load(text)
    attrs = {a["key"]: a["value"] for a in cfg["processors"]["resource/dpe"]["attributes"]}
    assert attrs == {"dpe.tenant": TENANT_A, "dpe.project": "orders", "dpe.environment": "prod",
                     "dpe.component": "streaming"}
    headers = cfg["exporters"]["otlphttp/dataobs"]["headers"]
    assert headers["X-DataObs-Tenant"] == TENANT_A
    assert headers["Authorization"] == "Bearer ${env:DATAOBS_INGEST_TOKEN}"


@pytest.mark.parametrize("project", ['a"\nb', "", "x: y\n- z"])
def test_collector_rejects_injection(project):
    with pytest.raises(ValueError):
        render_collector_config(ctx(), project, "prod", "streaming", "https://x.example.invalid")


def test_legacy_backends_still_render():
    from jinja2 import Environment
    from dpe_obs.collector import TEMPLATE_PATH
    t = Environment().from_string(TEMPLATE_PATH.read_text())
    out = yaml.safe_load(t.render(observability_backend="grafana", grafana_otlp_endpoint="https://g:4317"))
    assert out["exporters"]["otlp"]["endpoint"] == "https://g:4317"


def test_default_monitors_cover_required_signals_and_tenant_filter():
    catalog = load_catalog()
    assert {m["id"] for m in catalog} == {"kafka-consumer-lag", "database-health", "search-cluster-health",
                                          "job-failures"}
    for m in render_default_monitors(ctx()):
        assert {"term": {"dpe.tenant": TENANT_A}} in m["filter"]
        assert m["index"].startswith(f"dataobs-{TENANT_A}-")
        assert TENANT_B not in str(m) and "{{" not in str(m)


def test_monitor_without_tenant_filter_is_rejected():
    bad = [{"id": "x", "index": "dataobs-{{tenant_id}}-metrics-*", "filter": [{"term": {"dpe.component": "a"}}]}]
    with pytest.raises(ValueError):
        render_default_monitors(ctx(), bad)


class FakeTransport:
    def __init__(self, fail_on=None):
        self.sent, self.fail_on = [], fail_on

    def post(self, path, payload, timeout):
        if payload["dpe.resource_id"] == self.fail_on:
            raise ConnectionError("down")
        self.sent.append(payload)


def test_registration_tags_tenant_from_context_and_tolerates_failure():
    tr = FakeTransport(fail_on="r2")
    res = DataObsRegistrationClient(tr).register_resources(
        ctx(), "orders", "prod",
        [ResourceRegistration(resource_id=r, component="kafka", component_type="streaming") for r in ("r1", "r2")])
    assert res.registered == ["r1"] and res.failed == ["r2"]
    assert tr.sent[0]["dpe.tenant"] == TENANT_A and tr.sent[0]["kibana_space"] == f"dpe-{TENANT_A}"


def test_dedicated_mode_component():
    assert observability_component(ctx(), "p", "prod", "shared") is None
    spec = observability_component(ctx(), "p", "prod", "dedicated")
    assert spec["public_access"] is False and spec["tags"]["dpe_tenant"] == TENANT_A
    with pytest.raises(ValueError):
        observability_component(ctx(), "p", "prod", "dedicated", stack_version="9.5.0")


# --- telemetry / opt-out ------------------------------------------------------------------------------------------
def test_run_telemetry_emits_span_and_never_raises():
    spans = []

    class Span:
        def __init__(self, attrs):
            spans.append(attrs)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Tracer:
        def start_as_current_span(self, name, attributes):
            return Span(attributes)

    class Meter:
        def create_counter(self, name):
            raise AssertionError("not used")

    RunTelemetry(tracer=Tracer()).record_transition(ctx(), "run1", "p", "prod", "queued", "running")
    assert spans[0]["dpe.tenant"] == TENANT_A and spans[0]["dpe.run.to_state"] == "running"

    class Broken:
        def start_as_current_span(self, *a, **k):
            raise RuntimeError("x")

    RunTelemetry(tracer=Broken()).record_transition(ctx(), "run1", "p", "prod", None, "queued")


def test_opt_out_is_audited_and_role_checked():
    from dpe_store import InMemoryRepository
    repo = InMemoryRepository().for_tenant(ctx())
    setting = opt_out_of_observability(ctx(), repo.audit, "proj-1", "  not needed ")
    assert setting["observability_enabled"] is False
    events = repo.audit.list()
    assert [e.action for e in events] == ["observability.opt_out"]
    for bad in (ctx(role=Role.viewer), ctx(status=TenantStatus.suspended)):
        with pytest.raises(PermissionError):
            opt_out_of_observability(bad, repo.audit, "proj-1", "x")
    with pytest.raises(ValueError):
        opt_out_of_observability(ctx(), repo.audit, "proj-1", " ")
