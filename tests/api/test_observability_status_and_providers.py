from __future__ import annotations
import pytest
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_obs.license import LicenseStatus
from dpe_obs.version import evaluate_versions
from dpe_providers import default_registry
TRIAL = LicenseStatus(type="trial", status="active", expires_at="2030-01-31T00:00:00Z")


def _use(world, versions, license=TRIAL) -> None:
    world.client.app.dependency_overrides[get_version_status] = lambda: versions
    world.client.app.dependency_overrides[get_license_status] = lambda: license
def test_status_default_backend_is_elasticsearch(world, monkeypatch) -> None:
    monkeypatch.delenv("DPE_OBSERVABILITY_BACKEND", raising=False)
    _use(world, evaluate_versions("9.6.1", "9.6.1"))
    resp = world.client.get("/v1/observability/status", headers=world.headers("a", "viewer"))
    assert resp.status_code == 200
    assert resp.json() == {"backend": "elasticsearch", "version": "9.6.1", "status": "ok",
                           "capabilities": {"quality": False, "lineage": False, "pipelines": False, "slo": True,
                                            "alerting": True, "anomaly": True},
                           "mode": "external", "pilot_only": False, "capability_reasons": {}, "reason": None,
                           "license": {"type": "trial", "status": "active", "expires_at": "2030-01-31T00:00:00Z"}}
def test_status_reports_unsupported_and_degraded(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "dataobs")
    _use(world, evaluate_versions("9.5.0", "9.5.0"))
    body = world.client.get("/v1/observability/status", headers=world.headers("a")).json()
    assert body["backend"] == "dataobs" and body["status"] == "unsupported_version"
    assert not any(body["capabilities"].values())
    world.client.app.dependency_overrides.pop(get_version_status)
    world.client.app.dependency_overrides.pop(get_license_status)
    monkeypatch.delenv("DPE_ELASTICSEARCH_URL", raising=False)
    monkeypatch.delenv("DPE_KIBANA_URL", raising=False)
    body = world.client.get("/v1/observability/status", headers=world.headers("a")).json()
    assert body["status"] == "degraded" and body["version"] is None
def test_status_bundled_mode_and_license_gate(world, monkeypatch) -> None:
    monkeypatch.setenv("DPE_ELASTICSEARCH_MODE", "bundled")
    ok = evaluate_versions("9.6.1", "9.6.1")
    cases = [
        (LicenseStatus(type="basic", status="active"), "license_basic"),
        (LicenseStatus(type="trial", status="expired", expires_at="2020-01-01T00:00:00Z"), "license_expired"),
        (None, "license_unknown"),
    ]
    for license, reason in cases:
        _use(world, ok, license)
        body = world.client.get("/v1/observability/status", headers=world.headers("a", "viewer")).json()
        assert body["mode"] == "bundled" and body["pilot_only"] is True and body["reason"] == reason
        assert [body["capabilities"][k] for k in ("slo", "alerting", "anomaly")] == [False] * 3
        assert body["capability_reasons"] == {"slo": reason, "alerting": reason, "anomaly": reason}
    _use(world, evaluate_versions("9.5.0", "9.5.0"), TRIAL)
    body = world.client.get("/v1/observability/status", headers=world.headers("a", "viewer")).json()
    assert not any(body["capabilities"].values()) and body["license"]["expires_at"] == TRIAL.expires_at
    assert set(body["capability_reasons"].values()) == {"version_unsupported"}


def test_status_with_a_bad_setting_is_degraded_not_500(world, monkeypatch) -> None:
    _use(world, evaluate_versions("9.6.1", "9.6.1"))
    for name in ("DPE_OBSERVABILITY_BACKEND", "DPE_ELASTICSEARCH_MODE"):
        monkeypatch.delenv("DPE_OBSERVABILITY_BACKEND", raising=False)
        monkeypatch.delenv("DPE_ELASTICSEARCH_MODE", raising=False)
        monkeypatch.setenv(name, "bogus")
        resp = world.client.get("/v1/observability/status", headers=world.headers("a", "viewer"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded" and body["reason"] == "invalid_backend_setting"
        assert not any(body["capabilities"].values()) and "bogus" not in resp.text
    monkeypatch.delenv("DPE_ELASTICSEARCH_MODE")
    monkeypatch.setenv("DPE_OBSERVABILITY_BACKEND", "bogus")
    from dpe_api.app import create_app
    with pytest.raises(ValueError, match="DPE_OBSERVABILITY_BACKEND"):
        create_app()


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
