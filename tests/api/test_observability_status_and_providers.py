from __future__ import annotations
import pytest
from dpe_api.routes_observability import get_version_status
from dpe_obs.version import evaluate_versions
from dpe_providers import default_registry
def _use(world, versions) -> None:
    world.client.app.dependency_overrides[get_version_status] = lambda: versions
def test_status_default_backend_is_elasticsearch(world, monkeypatch) -> None:
    monkeypatch.delenv("DPE_OBSERVABILITY_BACKEND", raising=False)
    _use(world, evaluate_versions("9.6.1", "9.6.1"))
    resp = world.client.get("/v1/observability/status", headers=world.headers("a", "viewer"))
    assert resp.status_code == 200
    assert resp.json() == {"backend": "elasticsearch", "version": "9.6.1", "status": "ok",
                           "capabilities": {"quality": False, "lineage": False, "pipelines": False, "slo": True,
                                            "alerting": True, "anomaly": True}}
def test_status_reports_unsupported_and_degraded(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "dataobs")
    _use(world, evaluate_versions("9.5.0", "9.5.0"))
    body = world.client.get("/v1/observability/status", headers=world.headers("a")).json()
    assert body["backend"] == "dataobs" and body["status"] == "unsupported_version"
    assert not any(body["capabilities"].values())
    world.client.app.dependency_overrides.pop(get_version_status)
    monkeypatch.delenv("DPE_ELASTICSEARCH_URL", raising=False)
    monkeypatch.delenv("DPE_KIBANA_URL", raising=False)
    body = world.client.get("/v1/observability/status", headers=world.headers("a")).json()
    assert body["status"] == "degraded" and body["version"] is None
def test_status_requires_credential(world) -> None:
    assert world.client.get("/v1/observability/status").status_code == 401
def test_providers_list_carries_validated_false_for_every_provider(world) -> None:
    resp = world.client.get("/v1/providers", headers=world.headers("a", "viewer"))
    assert resp.status_code == 200
    items = resp.json()
    assert {p["provider_id"] for p in items} == {"aws", "azure", "gcp"}
    assert all(p["validated"] is False for p in items)
    assert all(c["component"] and c["modes"] for p in items for c in p["capabilities"])
def test_registry_validated_flag_is_read_from_the_adapter() -> None:
    registry = default_registry()
    assert all(p.validated is False for p in registry.list())
    registry.get("aws").validated = True
    assert {p.provider_id: p.validated for p in registry.list()}["aws"] is True
