from __future__ import annotations

from fastapi.testclient import TestClient

from dpe_api.app import create_app
from dpe_api.legacy_deprecation import LEGACY_DEPRECATION_DATE, LEGACY_SUNSET_HEADER, is_legacy_path

CONFIG = {
    "cloud_provider": "aws",
    "data_platforms": {"kafka": True},
    "configuration_management": "scripts",
    "aws": {"region": "us-east-1", "rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"}},
}


def test_sunset_header_matches_documented_date() -> None:
    from email.utils import parsedate_to_datetime

    assert parsedate_to_datetime(LEGACY_SUNSET_HEADER).date().isoformat() == LEGACY_DEPRECATION_DATE == "2027-06-30"


def test_legacy_routes_carry_deprecation_headers(auth_headers) -> None:
    client = TestClient(create_app())
    responses = [
        client.post("/projects", json={"name": "demo", "description": "d"}, headers=auth_headers),
        client.get("/projects/missing", headers=auth_headers),
        client.post("/blueprints/validate", json={"config": CONFIG}, headers=auth_headers),
        client.post("/policies/evaluate", json={"config": CONFIG}, headers=auth_headers),
        client.get("/audit/events", headers=auth_headers),
        client.get("/deployments/missing", headers=auth_headers),
        client.get("/projects/x"),  # unauthenticated error responses are marked too
    ]
    for response in responses:
        assert response.headers["Deprecation"] == "true", response.request.url
        assert response.headers["Sunset"] == LEGACY_SUNSET_HEADER


def test_v1_and_other_routes_have_no_deprecation_headers(auth_headers) -> None:
    client = TestClient(create_app())
    for path in ("/health", "/v1/me", "/v1/projects"):
        response = client.get(path, headers=auth_headers)
        assert "Deprecation" not in response.headers and "Sunset" not in response.headers, path


def test_legacy_path_detection() -> None:
    assert is_legacy_path("/deployments/abc/logs") and is_legacy_path("/audit/events")
    assert not is_legacy_path("/v1/deployments") and not is_legacy_path("/projectsx") and not is_legacy_path("/")


def test_legacy_plan_approve_apply_still_enforced(auth_headers) -> None:
    client = TestClient(create_app())
    project = client.post("/projects", json={"name": "p", "description": "d"}, headers=auth_headers).json()
    # apply without an approved plan is refused, and the refusal is also marked deprecated
    response = client.post(
        "/deployments/apply", json={"project_id": project["id"], "config": CONFIG}, headers=auth_headers)
    assert response.status_code in (400, 409)
    assert response.headers["Deprecation"] == "true"
