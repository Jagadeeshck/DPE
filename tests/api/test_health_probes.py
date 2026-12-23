from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from dpe_api import health
from dpe_api.app import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_healthz_needs_no_dependency_or_auth(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DPE_DATABASE_URL", raising=False)
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_without_database_is_503(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DPE_DATABASE_URL", raising=False)
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready",
                               "checks": {"database": "not_configured", "migrations": "unknown"}}


def test_readyz_unreachable_database_hides_the_url(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPE_DATABASE_URL", "postgresql://user:hunter2@127.0.0.1:1/none")
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "unreachable"
    assert "hunter2" not in response.text


@pytest.mark.parametrize("checks,code", [
    ({"database": "ok", "migrations": "ok"}, 200),
    ({"database": "ok", "migrations": "not_at_head"}, 503),
    ({"database": "ok", "migrations": "not_applied"}, 503),
])
def test_readyz_status_follows_checks(client: TestClient, monkeypatch: pytest.MonkeyPatch,
                                      checks: dict, code: int) -> None:
    monkeypatch.setattr(health, "checker", lambda: checks)
    response = client.get("/readyz")
    assert response.status_code == code
    assert response.json()["checks"] == checks


def test_migration_heads_is_a_single_head() -> None:
    assert len(health.migration_heads()) == 1


def test_readyz_against_real_postgres(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("DPE_TEST_DATABASE_URL not set")
    from dpe_store.migrate import upgrade
    upgrade(url)
    monkeypatch.setenv("DPE_DATABASE_URL", url)
    response = client.get("/readyz")
    assert response.status_code == 200, response.text
