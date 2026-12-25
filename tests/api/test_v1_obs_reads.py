from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
import pytest
from dpe_api.obs_dependencies import get_clock, get_obs_gateway
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_obs.gateway import ElasticsearchGateway
from dpe_obs.license import LicenseStatus
from dpe_obs.models import TENANT_FIELD
from dpe_obs.version import evaluate_versions
NOW = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
OK = evaluate_versions("9.6.1", "9.6.1")
TRIAL = LicenseStatus(type="trial", status="active", expires_at="2030-01-31T00:00:00Z")
READS = ["metrics?resource_id=r1&metric=cpu", "logs?resource_id=r1", "traces", "streams", "health?resource_id=r1",
         "quality", "lineage", "resources"]
class FakeSearch:
    """Records every search. ``hits`` are returned as-is, so tests can include another tenant's documents."""
    def __init__(self, hits: list[dict[str, Any]] | None = None, fail: bool = False) -> None:
        self.hits, self.fail, self.calls = hits or [], fail, []
    def search(self, *, index: str, body: dict[str, Any], request_timeout: float) -> dict[str, Any]:
        self.calls.append({"index": index, "body": body})
        if self.fail:
            raise RuntimeError("down")
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}
class RecordingGateway:
    """Gateway fake that records the tenant of each call."""
    def __init__(self) -> None:
        self.tenants: list[str] = []
    def _record(self, ctx, *args):
        from dpe_obs.models import GatewayResult
        self.tenants.append(ctx.tenant_id)
        return GatewayResult(data=None, observability_status="degraded")
    health = metrics = logs = traces = streams = quality = lineage = _record
def use(world, client: FakeSearch | None = None, versions=OK, gateway: Any = None) -> FakeSearch:
    client = client or FakeSearch()
    app = world.client.app
    app.dependency_overrides[get_version_status] = lambda: versions
    app.dependency_overrides[get_license_status] = lambda: TRIAL
    app.dependency_overrides[get_clock] = lambda: (lambda: NOW)
    gw = gateway or ElasticsearchGateway(client, lambda: versions, clock=lambda: NOW)
    app.dependency_overrides[get_obs_gateway] = lambda: gw
    return client
def get(world, path: str, tenant: str = "a", role: str = "viewer"):
    return world.client.get(f"/v1/observability/{path}", headers=world.headers(tenant, role))
def test_metrics_logs_traces_streams_return_tenant_documents(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "elasticsearch")
    tid = world.tenant_ids["a"]
    doc = {TENANT_FIELD: tid, "metric": "cpu", "value": 3}
    use(world, FakeSearch([doc]))
    for path, key in (("metrics?resource_id=r1&metric=cpu", "points"), ("logs?resource_id=r1", "items"),
                      ("traces", "items"), ("streams", "streams")):
        resp = get(world, path)
        assert resp.status_code == 200, (path, resp.text)
        body = resp.json()
        assert body["observability_status"] == "ok" and body["data"][key] == [doc] and "no_data" not in body


def test_health_reports_unknown_not_healthy_when_nothing_is_observed(world) -> None:
    use(world)
    body = get(world, "health?resource_id=r1&resource_id=r2").json()
    assert body["observability_status"] == "ok"
    assert [(s["resource_id"], s["state"]) for s in body["data"]] == [("r1", "unknown"), ("r2", "unknown")]
def test_empty_result_is_explicit_no_data(world) -> None:
    use(world)
    body = get(world, "logs?resource_id=r1").json()
    assert body == {"data": {"items": []}, "observability_status": "ok", "no_data": True}
    assert get(world, "health").json() == {"data": [], "observability_status": "ok", "no_data": True}
def test_degraded_and_unsupported_return_status_with_null_data(world) -> None:
    use(world, FakeSearch(fail=True))
    assert get(world, "logs?resource_id=r1").json() == {"data": None, "observability_status": "degraded"}
    use(world, versions=evaluate_versions("9.5.0", "9.5.0"))
    body = get(world, "metrics?resource_id=r1&metric=cpu").json()
    assert body == {"data": None, "observability_status": "unsupported_version"}
def test_unconfigured_elasticsearch_is_degraded(world, monkeypatch) -> None:
    monkeypatch.delenv("DPE_ELASTICSEARCH_URL", raising=False)
    monkeypatch.delenv("DPE_KIBANA_URL", raising=False)
    world.client.app.dependency_overrides[get_version_status] = lambda: OK
    world.client.app.dependency_overrides[get_license_status] = lambda: TRIAL
    for path in ("logs?resource_id=r1", "streams", "health?resource_id=r1"):
        body = get(world, path).json()
        assert body == {"data": None, "observability_status": "degraded"}
@pytest.mark.parametrize("path", ["quality", "lineage"])
def test_quality_and_lineage_need_dataobs(world, monkeypatch, path) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "elasticsearch")
    client = use(world)
    resp = get(world, path)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "capability_unavailable" and detail["reason"] == "arrives with DataObs"
    assert client.calls == []
def test_quality_and_lineage_are_served_with_dataobs(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "dataobs")
    use(world, FakeSearch([{TENANT_FIELD: world.tenant_ids["a"], "check": "x"}]))
    assert get(world, "quality").json()["data"] == {"checks": [{TENANT_FIELD: world.tenant_ids["a"], "check": "x"}]}
    assert get(world, "lineage").json()["observability_status"] == "ok"
@pytest.mark.parametrize("path", ["quality", "lineage"])
def test_capability_gate_fails_closed_when_the_status_cannot_be_computed(world, monkeypatch, path) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "not-a-backend")
    client = use(world, FakeSearch([{TENANT_FIELD: world.tenant_ids["a"], "check": "x"}]))
    resp = get(world, path)
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "observability_status_unavailable"
    assert "data" not in resp.json() and client.calls == []
def test_app_startup_rejects_an_invalid_backend_setting(monkeypatch) -> None:
    from dpe_api.app import create_app
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "not-a-backend")
    with pytest.raises(ValueError):
        create_app()
def test_unsupported_version_is_not_reported_as_missing_capability(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "elasticsearch")
    use(world, versions=evaluate_versions("9.5.0", "9.5.0"))
    assert get(world, "quality").json() == {"data": None, "observability_status": "unsupported_version"}
def test_time_range_defaults_to_last_hour_and_rejects_reversed(world) -> None:
    client = use(world)
    assert get(world, "logs?resource_id=r1").status_code == 200
    window = client.calls[-1]["body"]["query"]["bool"]["must"][-1]["range"]["@timestamp"]
    assert window == {"gte": "2025-03-10T11:00:00+00:00", "lte": "2025-03-10T12:00:00+00:00"}
    resp = get(world, "logs?resource_id=r1&from=2025-03-10T10:00:00Z&to=2025-03-10T09:00:00Z")
    assert resp.status_code == 422 and resp.json()["detail"]["code"] == "invalid_time_range"
def test_required_params_are_validated(world) -> None:
    use(world)
    assert get(world, "metrics?resource_id=r1").status_code == 422
    assert get(world, "logs").status_code == 422
def test_cross_tenant_documents_are_dropped(world) -> None:
    foreign = {TENANT_FIELD: world.tenant_ids["b"], "metric": "cpu", "value": 99}
    mine = {TENANT_FIELD: world.tenant_ids["a"], "metric": "cpu", "value": 1}
    use(world, FakeSearch([foreign, mine]))
    assert get(world, "metrics?resource_id=r1&metric=cpu").json()["data"]["points"] == [mine]
    assert get(world, "streams").json()["data"]["streams"] == [mine]
def test_gateway_receives_only_the_credentials_tenant(world) -> None:
    gateway = RecordingGateway()
    use(world, gateway=gateway)
    for path in ("metrics?resource_id=r1&metric=cpu", "logs?resource_id=r1", "traces", "streams", "health"):
        get(world, path, "a")
        get(world, path, "b")
    assert gateway.tenants[0::2] == [world.tenant_ids["a"]] * 5
    assert gateway.tenants[1::2] == [world.tenant_ids["b"]] * 5
    assert get(world, f"traces?tenant_id={world.tenant_ids['b']}").status_code == 403
@pytest.mark.parametrize("path", [p for p in READS if not p.startswith("resources")])
def test_query_tenant_id_mismatch_is_403(world, path) -> None:
    use(world)
    sep = "&" if "?" in path else "?"
    assert get(world, f"{path}{sep}tenant_id={world.tenant_ids['b']}").status_code == 403
def test_caller_input_cannot_remove_the_tenant_filter(world) -> None:
    tid = world.tenant_ids["a"]
    client = use(world)
    attacks = ["x", "*", "\" OR 1=1", "{\"match_all\":{}}", f"{tid}", "dpe.tenant", "a,b", "../../_all",
               "x\"}}],\"filter\":[]"]
    for attack in attacks:
        for path in ("metrics?resource_id={0}&metric={0}", "logs?resource_id={0}", "traces?resource_id={0}",
                     "streams?resource_id={0}", "health?resource_id={0}"):
            from urllib.parse import quote
            get(world, path.format(quote(attack, safe="")))
    assert client.calls
    for call in client.calls:
        assert call["index"].startswith(f"dataobs-{tid}-")
        bool_query = call["body"]["query"]["bool"]
        assert {"term": {TENANT_FIELD: tid}} in bool_query["filter"]
        assert len(bool_query["filter"]) == 1
        for clause in bool_query["must"]:  # caller input only ever lands in these fixed shapes under ``must``
            assert set(clause) in ({"terms"}, {"range"})
            assert set(clause.get("terms", {})) <= {"dpe.resource_id", "metric"}
def test_tenant_field_cannot_be_used_as_a_filter(world) -> None:
    client = use(world)
    # the only caller fields are resource_id and metric, which map to fixed field names
    get(world, f"metrics?resource_id={world.tenant_ids['b']}&metric=dpe.tenant")
    must = client.calls[0]["body"]["query"]["bool"]["must"]
    assert {"terms": {"dpe.resource_id": [world.tenant_ids["b"]]}} in must
    assert {"terms": {"metric": ["dpe.tenant"]}} in must
    assert client.calls[0]["body"]["query"]["bool"]["filter"] == [{"term": {TENANT_FIELD: world.tenant_ids["a"]}}]
def test_resources_are_listed_per_tenant_and_environment(world) -> None:
    use(world)
    from dpe.tenancy import Role, TenantContext
    ctx_a = TenantContext(world.tenant_ids["a"], "a-admin", Role.admin)
    ctx_b = TenantContext(world.tenant_ids["b"], "b-admin", Role.admin)
    mine = world.repo.for_tenant(ctx_a).platform_resources.register("kafka", "aws", "ext-1", "broker", "env-1")
    world.repo.for_tenant(ctx_a).platform_resources.register("kafka", "aws", "ext-2", "other", "env-2")
    world.repo.for_tenant(ctx_b).platform_resources.register("kafka", "aws", "ext-3", "theirs", "env-1")
    body = get(world, "resources").json()
    assert body["observability_status"] == "ok"
    assert sorted(r["name"] for r in body["data"]) == ["broker", "other"]
    only = get(world, "resources?environment_id=env-1").json()["data"]
    assert [r["id"] for r in only] == [mine.id]
    assert get(world, "resources", "default").json() == {"data": [], "observability_status": "ok", "no_data": True}
    assert get(world, f"resources?tenant_id={world.tenant_ids['b']}").status_code == 403
def test_reads_need_a_credential(world) -> None:
    use(world)
    for path in READS:
        assert world.client.get(f"/v1/observability/{path}").status_code == 401
