from __future__ import annotations

from dpe.tenancy import Role, TenantContext
from dpe_store.models import EnvironmentType


def _ctx(world, tenant: str) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)


def _setup(world, tenant: str = "a", provider_id: str | None = None) -> dict:
    repo = world.repo.for_tenant(_ctx(world, tenant))
    project = repo.projects.create("p", provider_id=provider_id)
    env = repo.environments.create(project.id, "env", EnvironmentType.development)
    return {"project_id": project.id, "environment_id": env.id}


def _validate(world, body: dict, tenant: str = "a", role: str = "admin"):
    return world.client.post("/v1/blueprints/validate", json=body, headers=world.headers(tenant, role))


def _save(world, body: dict, tenant: str = "a"):
    return world.client.post("/v1/blueprints", json=body, headers=world.headers(tenant))


def _versions(world, blueprint_id: str, tenant: str = "a") -> list[dict]:
    resp = world.client.get(f"/v1/blueprints/{blueprint_id}/versions", headers=world.headers(tenant))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_valid_body_is_valid(world) -> None:
    ids = _setup(world)
    resp = _validate(world, {**ids, "components": [{"type": "kafka", "mode": "managed"}]})
    assert resp.status_code == 200
    assert resp.json() == {"valid": True, "errors": []}


def test_all_schema_errors_are_returned_together(world) -> None:
    ids = _setup(world)
    components = [
        {"mode": "managed"},
        "not-an-object",
        {"type": "kafka", "mode": 3, "settings": [], "public": "yes", "name": 5},
    ]
    body = _validate(world, {**ids, "components": components}).json()
    assert body["valid"] is False
    assert {e["index"] for e in body["errors"]} == {0, 1, 2}
    assert len([e for e in body["errors"] if e["index"] == 2]) == 4


def test_provider_errors_name_component_and_provider(world) -> None:
    ids = _setup(world)
    components = [{"type": "quantum_db"}, {"type": "compute", "mode": "teleport"}]
    body = _validate(world, {**ids, "components": components, "provider_id": "aws"}).json()
    assert body["valid"] is False
    by_index = {e["index"]: e["message"] for e in body["errors"]}
    assert "quantum_db" in by_index[0] and "aws" in by_index[0]
    assert "teleport" in by_index[1] and "compute" in by_index[1] and "aws" in by_index[1]


def test_project_provider_id_is_honoured(world) -> None:
    ids = _setup(world, provider_id="aws")
    body = _validate(world, {**ids, "components": [{"type": "quantum_db"}]}).json()
    assert body["valid"] is False
    assert "quantum_db" in body["errors"][0]["message"] and "aws" in body["errors"][0]["message"]


def test_unknown_provider_and_duplicate_component(world) -> None:
    ids = _setup(world)
    body = _validate(world, {**ids, "components": [{"type": "streaming"}], "provider_id": "nope"}).json()
    assert [e["message"] for e in body["errors"]] == ["unknown provider 'nope'"]
    body = _validate(world, {**ids, "components": [{"type": "streaming"}, {"type": "streaming"}],
                             "provider_id": "aws"}).json()
    assert len(body["errors"]) == 1 and "duplicate component 'streaming'" in body["errors"][0]["message"]


def test_no_provider_still_saves(world) -> None:
    ids = _setup(world)
    resp = _save(world, {**ids, "components": [{"type": "kafka", "mode": "managed"}]})
    assert resp.status_code == 201
    assert resp.json()["version"] == 1


def test_invalid_body_returns_422_and_saves_nothing(world) -> None:
    ids = _setup(world)
    first = _save(world, {**ids, "components": [{"type": "streaming"}], "provider_id": "aws"}).json()
    resp = _save(world, {**ids, "components": [{"type": "quantum_db"}, {"mode": "x"}], "provider_id": "aws"})
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "blueprint_invalid" and len(detail["errors"]) == 2
    assert len(_versions(world, first["id"])) == 1


def test_cross_tenant_and_unknown_ids_look_identical(world) -> None:
    ids = _setup(world, "a")
    body = {**ids, "components": []}
    cross = _validate(world, body, tenant="b")
    unknown = _validate(world, {**body, "environment_id": "no-such-env"}, tenant="a")
    unknown_project = _validate(world, {**body, "project_id": "no-such-project"}, tenant="a")
    assert cross.status_code == unknown.status_code == unknown_project.status_code == 404
    assert cross.json() == unknown.json() == unknown_project.json()


def test_environment_of_another_project_is_not_found(world) -> None:
    ids = _setup(world, "a")
    other = world.repo.for_tenant(_ctx(world, "a")).projects.create("other")
    resp = _validate(world, {**ids, "project_id": other.id, "components": []})
    assert resp.status_code == 404


def test_body_tenant_mismatch_is_403(world) -> None:
    ids = _setup(world, "a")
    resp = _validate(world, {**ids, "components": [], "tenant_id": world.tenant_ids["b"]})
    assert resp.status_code == 403


def test_viewer_cannot_validate(world) -> None:
    ids = _setup(world, "a")
    assert _validate(world, {**ids, "components": []}, role="viewer").status_code == 403


def test_versions_increase_and_earlier_versions_stay_unchanged(world) -> None:
    ids = _setup(world)
    saved = [_save(world, {**ids, "components": [{"type": "streaming", "name": f"s{i}"}]}).json() for i in range(3)]
    assert [b["version"] for b in saved] == [1, 2, 3]
    versions = _versions(world, saved[0]["id"])
    assert [b["version"] for b in versions] == [1, 2, 3]
    assert versions == saved
