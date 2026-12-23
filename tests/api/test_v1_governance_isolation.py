"""Tenant isolation of the governance routes: 404 for other tenants, 403 for a foreign body tenant, read-only when
suspended, role checks."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from dpe.tenancy import Role, TenantContext
from dpe_api.dependencies import get_runner
from dpe_store.models import ConnectionStatus, EnvironmentType, SecretRef

NOW = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)
MISSING = "00000000-0000-4000-8000-0000000000ff"


class FakeRunner:
    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        return {"outputs": {}}


@pytest.fixture(autouse=True)
def runner(world, tmp_path, monkeypatch):
    monkeypatch.setenv("DPE_WORK_ROOT", str(tmp_path))
    world.client.app.dependency_overrides[get_runner] = lambda: FakeRunner()


def _ids(world, tenant: str = "a") -> dict:
    """Project, production environment, plan run and change request owned by ``tenant``."""
    repo = world.repo.for_tenant(TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin))
    project = repo.projects.create("p")
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/conn", scope=world.tenant_ids[tenant])
    conn = repo.connections.create("aws", "conn", ref)
    repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = repo.accounts.create("aws", "111122223333", conn.id)
    repo.accounts.set_status(account.id, ConnectionStatus.active)
    env = repo.environments.create(project.id, "env", EnvironmentType.production, account_id=account.id)
    bp = world.client.post(
        "/v1/blueprints",
        headers=world.headers(tenant),
        json={
            "project_id": project.id,
            "environment_id": env.id,
            "components": [],
            "constraints": {"observability": {"enabled": True}},
        },
    ).json()
    run = world.client.post(
        "/v1/deployments/plan",
        headers=world.headers(tenant),
        json={"blueprint_id": bp["id"], "blueprint_version": bp["version"]},
    ).json()
    cr = world.client.post(
        "/v1/change-requests",
        headers=world.headers(tenant),
        json={"environment_id": env.id, "plan_run_id": run["id"], "blueprint_version": bp["version"]},
    )
    assert cr.status_code == 201, cr.text
    return {
        "project": project.id,
        "env": env.id,
        "run": run["id"],
        "version": bp["version"],
        "cr": cr.json()["id"],
        "tenant": world.tenant_ids[tenant],
    }


def _profile() -> dict:
    return {"required_approvals": 2}


def _requests(ids: dict, **overrides) -> dict:
    """name -> (method, path, json) for every governance route. ``overrides`` replace ids (for missing-id checks)."""
    i = {**ids, **overrides}
    return {
        "get_profile": ("GET", f"/v1/governance/profiles/{i['env']}", None),
        "put_profile": ("PUT", f"/v1/governance/profiles/{i['env']}", _profile()),
        "get_path": ("GET", f"/v1/projects/{i['project']}/promotion-path", None),
        "put_path": ("PUT", f"/v1/projects/{i['project']}/promotion-path", {"ordered_environment_ids": [i["env"]]}),
        "freeze": (
            "POST",
            "/v1/freezes",
            {"environment_ids": [i["env"]], "start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat()},
        ),
        "create_cr": (
            "POST",
            "/v1/change-requests",
            {"environment_id": i["env"], "plan_run_id": i["run"], "blueprint_version": i["version"]},
        ),
        "get_cr": ("GET", f"/v1/change-requests/{i['cr']}", None),
        "get_evidence": ("GET", f"/v1/change-requests/{i['cr']}/evidence", None),
        "break_glass": ("POST", f"/v1/change-requests/{i['cr']}/break-glass", {"reason": "outage"}),
        "create_package": ("POST", f"/v1/change-requests/{i['cr']}/package", {}),
        "get_package": ("GET", f"/v1/change-requests/{i['cr']}/package", None),
        "attach_ticket": ("POST", f"/v1/change-requests/{i['cr']}/ticket", {"ticket_ref": "CHG0001"}),
        "put_integration": (
            "PUT",
            "/v1/integrations/servicenow",
            {
                "instance_url": "https://acme.service-now.com",
                "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{i['tenant']}/servicenow",
                           "scope": i["tenant"]},
            },
        ),
    }


def _send(world, tenant: str, spec: tuple, role: str = "admin", **body_extra):
    method, path, body = spec
    json = {**body, **body_extra} if body is not None else None
    return world.client.request(method, path, json=json, headers=world.headers(tenant, role))


ROUTES = [
    r
    for r in _requests({"env": "e", "project": "p", "run": "r", "version": 1, "cr": "c", "tenant": "t"})
    if r != "put_integration"
]  # the integration is per tenant and has no id to probe
WRITES = [
    "put_profile",
    "put_path",
    "freeze",
    "create_cr",
    "break_glass",
    "create_package",
    "attach_ticket",
    "put_integration",
]


@pytest.mark.parametrize("name", ROUTES)
def test_cross_tenant_access_looks_like_a_missing_id(world, name) -> None:
    ids = _ids(world, "a")
    missing = {"env": MISSING, "project": MISSING, "run": MISSING, "cr": MISSING}
    if name in ("create_cr",):
        missing = {"env": MISSING}
    cross = _send(world, "b", _requests(ids)[name])
    absent = _send(world, "b", _requests(ids, **missing)[name])
    assert cross.status_code == 404
    assert (cross.status_code, cross.json()) == (absent.status_code, absent.json())
    # nothing leaked or changed for the owner
    assert world.client.get(f"/v1/change-requests/{ids['cr']}", headers=world.headers("a")).json()["kind"] == "standard"


@pytest.mark.parametrize("name", WRITES)
def test_body_tenant_mismatch_is_403(world, name) -> None:
    ids = _ids(world, "a")
    resp = _send(world, "a", _requests(ids)[name], tenant_id=world.tenant_ids["b"])
    assert resp.status_code == 403 and resp.json() == {"detail": "tenant_mismatch"}
    own = _send(world, "a", _requests(ids)[name], tenant_id=world.tenant_ids["a"])
    assert own.status_code < 300, own.text


@pytest.mark.parametrize("name", WRITES)
def test_suspended_tenant_cannot_write(world, name) -> None:
    ids = _ids(world, "a")
    world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    resp = _send(world, "a", _requests(ids)[name])
    assert resp.status_code == 403 and resp.json() == {"detail": "tenant_suspended"}
    assert _send(world, "a", _requests(ids)["get_cr"]).status_code == 200


@pytest.mark.parametrize(
    "name,allowed",
    [
        ("put_profile", {"admin"}),
        ("put_path", {"admin"}),
        ("freeze", {"admin"}),
        ("break_glass", {"admin"}),
        ("create_cr", {"builder", "approver"}),
        ("create_package", {"builder", "approver"}),
        ("attach_ticket", {"builder", "approver"}),
        ("put_integration", {"admin"}),
    ],
)
def test_roles_on_write_routes(world, name, allowed) -> None:
    ids = _ids(world, "a")
    for role in ("viewer", "builder", "approver"):
        resp = _send(world, "a", _requests(ids)[name], role=role)
        assert (resp.status_code != 403) == (role in allowed), (role, resp.text)
    assert _send(world, "a", _requests(ids)[name], role="admin").status_code < 300


@pytest.mark.parametrize("name", ["get_profile", "get_path", "get_cr"])
def test_viewer_can_read(world, name) -> None:
    ids = _ids(world, "a")
    assert _send(world, "a", _requests(ids)[name], role="viewer").status_code == 200


def test_integration_and_tickets_of_one_tenant_are_invisible_to_another(world) -> None:
    ids, other = _ids(world, "a"), _ids(world, "b")
    assert _send(world, "a", _requests(ids)["put_integration"]).status_code == 200
    assert (
        world.repo.for_tenant(TenantContext(world.tenant_ids["b"], "b-admin", Role.admin)).integrations.get(
            "servicenow"
        )
        is None
    )
    # a tenant cannot point the integration at another tenant's secret reference
    foreign = _requests({**other, "tenant": world.tenant_ids["a"]})["put_integration"]
    assert _send(world, "b", foreign).status_code == 422
    # a package of tenant a is not served to tenant b, and attaching a ticket there changes nothing for a
    assert _send(world, "a", _requests(ids)["create_package"]).status_code == 201
    assert _send(world, "b", _requests(ids)["get_package"]).status_code == 404
    assert _send(world, "b", _requests(ids)["attach_ticket"]).status_code == 404
    assert world.client.get(f"/v1/change-requests/{ids['cr']}", headers=world.headers("a")).json()["ticket_ref"] is None


def test_evidence_of_one_tenant_is_invisible_to_another(world) -> None:
    ids = _ids(world, "a")
    assert _send(world, "a", _requests(ids)["get_evidence"]).status_code == 404  # not closed yet
    approved = world.client.post(
        f"/v1/deployments/{ids['run']}/approve", json={}, headers=world.headers("a", "approver")
    )
    assert approved.status_code == 200, approved.text
    applied = world.client.post(
        "/v1/deployments/apply",
        headers=world.headers("a"),
        json={"plan_run_id": ids["run"], "blueprint_version": ids["version"], "change_request_id": ids["cr"]},
    )
    assert applied.status_code == 202, applied.text
    owner = _send(world, "a", _requests(ids)["get_evidence"], role="viewer")
    assert owner.status_code == 200 and owner.json()["checksum"]
    cross = _send(world, "b", _requests(ids)["get_evidence"])
    absent = _send(world, "b", _requests(ids, cr=MISSING)["get_evidence"])
    assert cross.status_code == 404 and (cross.status_code, cross.json()) == (absent.status_code, absent.json())
    other = world.repo.for_tenant(TenantContext(world.tenant_ids["b"], "b-admin", Role.admin))
    assert other.evidence.get_for(ids["cr"]) is None


@pytest.mark.parametrize("name", ["get_package"])
def test_package_is_404_until_one_is_built(world, name) -> None:
    ids = _ids(world, "a")
    assert _send(world, "a", _requests(ids)[name]).status_code == 404
    assert _send(world, "a", _requests(ids)["create_package"]).status_code == 201
    assert _send(world, "a", _requests(ids)[name], role="viewer").status_code == 200


def test_profile_floor_default_and_validation(world) -> None:
    ids = _ids(world, "a")
    env_url = f"/v1/governance/profiles/{ids['env']}"
    admin = world.headers("a")
    assert world.client.get(env_url, headers=admin).json()["required_approvals"] == 1
    assert world.client.put(env_url, json={"required_approvals": 0}, headers=admin).status_code == 422
    assert (
        world.client.put("/v1/governance/profiles/default", json={"required_approvals": 3}, headers=admin).status_code
        == 200
    )
    assert world.client.get(env_url, headers=admin).json()["required_approvals"] == 3
    other = world.client.get("/v1/governance/profiles/default", headers=world.headers("b")).json()
    assert other["required_approvals"] == 0
    bad = {
        "required_approvals": 1,
        "allowed_windows": [{"start": NOW.isoformat(), "end": NOW.isoformat(), "recurrence": "monthly"}],
    }
    assert world.client.put(env_url, json=bad, headers=admin).status_code == 422


def test_promotion_path_rejects_foreign_and_duplicate_environments(world) -> None:
    ids, other = _ids(world, "a"), _ids(world, "b")
    url = f"/v1/projects/{ids['project']}/promotion-path"
    assert (
        world.client.put(url, json={"ordered_environment_ids": [other["env"]]}, headers=world.headers("a")).status_code
        == 404
    )
    assert (
        world.client.put(
            url, json={"ordered_environment_ids": [ids["env"], ids["env"]]}, headers=world.headers("a")
        ).status_code
        == 422
    )


def test_change_request_with_stale_version_or_wrong_environment(world) -> None:
    ids = _ids(world, "a")
    stale = world.client.post(
        "/v1/change-requests",
        headers=world.headers("a"),
        json={"environment_id": ids["env"], "plan_run_id": ids["run"], "blueprint_version": ids["version"] + 1},
    )
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "plan_stale"
    repo = world.repo.for_tenant(TenantContext(world.tenant_ids["a"], "a-admin", Role.admin))
    second = repo.environments.create(ids["project"], "other", EnvironmentType.development)
    wrong = world.client.post(
        "/v1/change-requests",
        headers=world.headers("a"),
        json={"environment_id": second.id, "plan_run_id": ids["run"], "blueprint_version": ids["version"]},
    )
    assert wrong.status_code == 422


def test_change_request_records_plan_policy_and_cost(world) -> None:
    ids = _ids(world, "a")
    body = world.client.get(f"/v1/change-requests/{ids['cr']}", headers=world.headers("a")).json()
    assert body["state"] == "open" and body["unmet_conditions"] == ["approvals"]
    assert set(body["details"]) == {"plan_summary", "policy_results", "cost_estimate", "security_findings"}
    assert body["details"]["security_findings"] == [] and body["details"]["cost_estimate"]["currency"] == "USD"
