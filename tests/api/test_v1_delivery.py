from __future__ import annotations
import json
import secrets
from datetime import datetime, timezone
from typing import Any
import pytest
from dpe.secrets import SecretBackendUnavailable, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.dependencies import get_secret_resolver
from dpe_api.obs_dependencies import get_clock, get_delivery_indexer, get_obs_gateway
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_obs.delivery.importers import MAX_BODY_BYTES as MAX_IMPORT_BYTES
from dpe_obs.delivery.webhook import MAX_WEBHOOK_BYTES, sign_body
from dpe_obs.gateway import ElasticsearchGateway
from dpe_obs.license import LicenseStatus
from dpe_obs.models import TENANT_FIELD
from dpe_obs.version import evaluate_versions
NOW = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
OK = evaluate_versions("9.6.1", "9.6.1")
BACKEND = "aws-secretsmanager"
BAD_SIGNATURE = "sha256=" + "0" * 64
GITHUB_DEPLOY = {
    "deployment": {"id": 9, "sha": "def456", "ref": "main", "environment": "production",
                   "created_at": "2025-03-10T10:00:00Z"},
    "deployment_status": {"state": "success", "created_at": "2025-03-10T10:02:00Z", "environment": "production"},
    "repository": {"full_name": "acme/orders"},
}
SARIF = {"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "runs": [{
    "tool": {"driver": {"name": "semgrep"}},
    "results": [{"ruleId": "py.sql-injection", "level": "error", "message": {"text": "SQL built from input"}}]}]}
class FakeSearch:
    def __init__(self, hits: list[dict[str, Any]] | None = None, fail: bool = False) -> None:
        self.hits, self.fail, self.calls = hits or [], fail, []
    def search(self, *, index: str, body: dict[str, Any], request_timeout: float) -> dict[str, Any]:
        self.calls.append({"index": index, "body": body})
        if self.fail:
            raise RuntimeError("down")
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}
class FakeIndexer:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any], str]] = []
    def index(self, index: str, document: dict[str, Any], doc_id: str) -> None:
        self.items.append((index, document, doc_id))
class SecretBackend:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
    def fetch(self, name: str) -> str:
        if name not in self.values:
            raise SecretBackendUnavailable("not found")
        return self.values[name]
class Env:
    def __init__(self, world, client: FakeSearch | None = None) -> None:
        self.world, self.client = world, client or FakeSearch()
        self.indexer, self.backend = FakeIndexer(), SecretBackend()
        app = world.client.app
        app.dependency_overrides[get_version_status] = lambda: OK
        app.dependency_overrides[get_license_status] = lambda: LicenseStatus(type="trial", status="active")
        app.dependency_overrides[get_clock] = lambda: (lambda: NOW)
        gateway = ElasticsearchGateway(self.client, lambda: OK, clock=lambda: NOW)
        app.dependency_overrides[get_obs_gateway] = lambda: gateway
        app.dependency_overrides[get_delivery_indexer] = lambda: self.indexer
        resolver = SecretResolver({BACKEND: self.backend})
        app.dependency_overrides[get_secret_resolver] = lambda: resolver
    def register(self, tenant: str = "a") -> tuple[str, str]:
        tid = self.world.tenant_ids[tenant]
        name = f"dpe/tenants/{tid}/dataobs-hook"
        key = secrets.token_hex(16)
        self.backend.values[name] = key
        resp = self.world.client.put("/v1/integrations/dataobs", headers=self.world.headers(tenant), json={
            "secret_ref": {"backend": BACKEND, "name": name, "scope": tid}})
        assert resp.status_code == 200, resp.text
        return resp.json()["registration_id"], key
    def hook(self, source: str, payload: Any, registration: str | None, key: str | None, raw: bytes | None = None,
             signature: str | None = "auto"):
        body = raw if raw is not None else json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if registration is not None:
            headers["X-DPE-Registration"] = registration
        if signature == "auto" and key is not None:
            headers["X-DPE-Signature"] = sign_body(key, body)
        elif signature not in (None, "auto"):
            headers["X-DPE-Signature"] = signature
        return self.world.client.post(f"/v1/hooks/delivery/{source}", content=body, headers=headers)
    def audit(self, tenant: str = "a", action: str = "security.webhook.rejected") -> list:
        ctx = TenantContext(self.world.tenant_ids[tenant], "x", Role.admin)
        return [e for e in self.world.repo.for_tenant(ctx).audit.list() if e.action == action]
def mine(world, tenant: str = "a", **extra: Any) -> dict[str, Any]:
    return {TENANT_FIELD: world.tenant_ids[tenant], **extra}
def delivery_doc(world, tenant: str = "a", status: str = "succeeded", run: str = "1") -> dict[str, Any]:
    return mine(world, tenant, **{
        "@timestamp": "2025-03-09T10:00:00+00:00", "dpe.project": "orders", "dpe.environment_type": "production",
        "delivery.source": "github", "delivery.kind": "deployment", "delivery.run_id": run,
        "delivery.status": status, "delivery.finished_at": "2025-03-09T10:00:00+00:00",
        "delivery.commit_time": "2025-03-09T09:00:00+00:00"})
def get(world, path: str, tenant: str = "a", role: str = "viewer"):
    return world.client.get(path, headers=world.headers(tenant, role))
# -- reads -------------------------------------------------------------------------------------------------------
def test_runs_dora_and_findings_return_the_tenants_data(world) -> None:
    finding = mine(world, **{"@timestamp": "2025-03-10T11:00:00+00:00", "security.tool": "semgrep",
                             "security.kind": "sast", "security.rule_id": "r1", "security.severity": "high",
                             "security.title": "t", "dpe.project": "orders"})
    Env(world, FakeSearch([delivery_doc(world, run="1"), delivery_doc(world, status="failed", run="2")]))
    runs = get(world, "/v1/delivery/runs").json()
    assert runs["observability_status"] == "ok" and [r["run_id"] for r in runs["data"]] == ["1", "2"]
    dora = get(world, "/v1/delivery/dora?from=2025-03-01T00:00:00Z&to=2025-03-10T00:00:00Z").json()
    assert dora["status"] == "ok" and dora["change_failure_rate"] == 0.5 and dora["observability_status"] == "ok"
    assert dora["deployment_frequency_per_day"] == pytest.approx(1 / 9)
    Env(world, FakeSearch([finding]))
    found = get(world, "/v1/security/findings").json()
    assert found["data"][0]["rule_id"] == "r1" and found["data"][0]["severity"] == "high"
def test_dora_is_no_data_without_events_and_never_zero_when_degraded(world) -> None:
    Env(world)
    body = get(world, "/v1/delivery/dora").json()
    assert body["status"] == "no_data" and body["change_failure_rate"] is None
    Env(world, FakeSearch(fail=True))
    assert get(world, "/v1/delivery/dora").json() == {"status": "no_data", "observability_status": "degraded"}
    assert get(world, "/v1/delivery/runs").json() == {"data": None, "observability_status": "degraded"}
    assert get(world, "/v1/delivery/dora?from=2025-03-10T10:00:00Z&to=2025-03-10T09:00:00Z").status_code == 422
def test_delivery_reads_drop_other_tenants_documents(world) -> None:
    env = Env(world, FakeSearch([delivery_doc(world, "b", run="foreign"), delivery_doc(world, run="own")]))
    assert [r["run_id"] for r in get(world, "/v1/delivery/runs").json()["data"]] == ["own"]
    assert get(world, "/v1/security/findings").json()["data"] == []
    for call in env.client.calls:
        assert call["index"].startswith(f"dataobs-{world.tenant_ids['a']}-")
        assert {"term": {TENANT_FIELD: world.tenant_ids["a"]}} in call["body"]["query"]["bool"]["filter"]
@pytest.mark.parametrize("path", ["/v1/delivery/runs", "/v1/delivery/dora", "/v1/security/findings"])
def test_read_routes_reject_a_foreign_tenant_id_and_missing_credentials(world, path) -> None:
    Env(world)
    assert get(world, f"{path}?tenant_id={world.tenant_ids['b']}").status_code == 403
    assert world.client.get(path).status_code == 401
# -- import ------------------------------------------------------------------------------------------------------
def project(world, tenant: str = "a") -> str:
    ctx = TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)
    return world.repo.for_tenant(ctx).projects.create("p").id
def do_import(world, tenant: str = "a", role: str = "builder", params: str = "", payload: Any = SARIF,
              content: bytes | None = None):
    body = content if content is not None else json.dumps(payload).encode()
    return world.client.post(f"/v1/security/findings/import?{params}", content=body,
                             headers={**world.headers(tenant, role), "Content-Type": "application/json"})
def test_import_indexes_findings_for_the_tenant_and_audits(world) -> None:
    env = Env(world)
    pid = project(world)
    resp = do_import(world, params=f"project_id={pid}")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"imported": 1, "format": "sarif", "components": 0}
    (index, document, _), = env.indexer.items
    assert index == f"dataobs-{world.tenant_ids['a']}-security-2025.03"
    assert document[TENANT_FIELD] == world.tenant_ids["a"] and document["security.tool"] == "semgrep"
    assert [e.resource_id for e in env.audit(action="security.findings.imported")] == [pid]
def test_import_requires_write_role(world) -> None:
    env = Env(world)
    pid = project(world)
    assert do_import(world, role="viewer", params=f"project_id={pid}").status_code == 403
    assert env.indexer.items == []
def test_import_is_forbidden_for_a_suspended_tenant(world) -> None:
    env = Env(world)
    pid = project(world)
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = do_import(world, params=f"project_id={pid}")
    assert resp.status_code == 403 and resp.json() == {"detail": "tenant_suspended"}
    assert env.indexer.items == []
def test_import_rejects_unprocessable_reports(world) -> None:
    Env(world)
    pid = project(world)
    assert do_import(world, params=f"project_id={pid}", payload={"x": 1}).status_code == 422
    assert do_import(world, params=f"project_id={pid}", content=b"not json").status_code == 422
    assert do_import(world, params=f"project_id={pid}", payload=[1, 2]).status_code == 422
    assert do_import(world, params="").status_code == 422
def test_import_of_another_tenants_project_or_environment_is_404(world) -> None:
    env = Env(world)
    other = project(world, "b")
    assert do_import(world, params=f"project_id={other}").status_code == 404
    own = project(world)
    assert do_import(world, params=f"project_id={own}&environment_id=nope").status_code == 404
    assert do_import(world, params="project_id=nope").json() == do_import(world, params=f"project_id={other}").json()
    assert env.indexer.items == []
def test_import_with_a_foreign_tenant_id_is_403(world) -> None:
    env = Env(world)
    pid = project(world)
    foreign = world.tenant_ids["b"]
    assert do_import(world, params=f"project_id={pid}&tenant_id={foreign}").status_code == 403
    assert do_import(world, params=f"project_id={pid}", payload={**SARIF, "tenant_id": foreign}).status_code == 403
    assert do_import(world, params=f"project_id={pid}",
                     payload={**SARIF, "tenant_id": world.tenant_ids["a"]}).status_code == 200
    assert len(env.indexer.items) == 1
def test_import_without_observability_storage_is_503(world) -> None:
    Env(world)
    world.client.app.dependency_overrides.pop(get_delivery_indexer)
    pid = project(world)
    resp = do_import(world, params=f"project_id={pid}")
    assert resp.status_code == 503 and resp.json()["detail"]["code"] == "observability_unavailable"
def test_import_oversize_is_413(world) -> None:
    Env(world)
    pid = project(world)
    assert do_import(world, params=f"project_id={pid}", content=b" " * (MAX_IMPORT_BYTES + 1)).status_code == 413
# -- webhook -----------------------------------------------------------------------------------------------------
def test_valid_signature_is_accepted_and_indexed_for_the_registrations_tenant(world) -> None:
    env = Env(world)
    registration, key = env.register()
    resp = env.hook("github", GITHUB_DEPLOY, registration, key)
    assert resp.status_code == 202 and resp.json() == {"indexed": 1}
    (index, document, _), = env.indexer.items
    assert index == f"dataobs-{world.tenant_ids['a']}-delivery-2025.03"
    assert document[TENANT_FIELD] == world.tenant_ids["a"] and document["delivery.status"] == "succeeded"
    payload = {**GITHUB_DEPLOY, "tenant_id": world.tenant_ids["b"]}
    assert env.hook("github", payload, registration, key).status_code == 202
    assert env.indexer.items[-1][1][TENANT_FIELD] == world.tenant_ids["a"]  # the body never selects the tenant
def test_invalid_or_missing_signature_is_401_with_a_security_audit_event(world) -> None:
    env = Env(world)
    registration, key = env.register()
    assert env.hook("github", GITHUB_DEPLOY, registration, key, signature=BAD_SIGNATURE).status_code == 401
    assert env.hook("github", GITHUB_DEPLOY, registration, key, signature=None).status_code == 401
    assert env.indexer.items == []
    events = env.audit()
    assert len(events) == 1 and events[0].resource_id == "github"  # throttled to one per window
    assert key not in json.dumps([e.metadata for e in events])
def test_unknown_registration_gets_the_same_401_body(world) -> None:
    env = Env(world)
    registration, key = env.register()
    bad = env.hook("github", GITHUB_DEPLOY, registration, key, signature=BAD_SIGNATURE)
    unknown = env.hook("github", GITHUB_DEPLOY, "no-such-registration", key)
    absent = env.hook("github", GITHUB_DEPLOY, None, key)
    assert bad.status_code == unknown.status_code == absent.status_code == 401
    assert bad.json() == unknown.json() == absent.json()
def test_oversize_body_is_rejected_before_the_signature_is_checked(world, monkeypatch) -> None:
    env = Env(world)
    registration, key = env.register()
    calls: list[int] = []
    monkeypatch.setattr("dpe_obs.delivery.webhook.verify_signature", lambda *a, **k: calls.append(1) or True)
    resp = env.hook("github", None, registration, key, raw=b" " * (MAX_WEBHOOK_BYTES + 1), signature="x")
    assert resp.status_code == 413 and calls == []
    chunked = world.client.post("/v1/hooks/delivery/github", headers={"X-DPE-Registration": registration},
                                content=iter([b" " * MAX_WEBHOOK_BYTES, b" "]))
    assert chunked.status_code == 413 and calls == [] and env.indexer.items == []
def test_unknown_source_is_404_and_unprocessable_payload_is_422(world) -> None:
    env = Env(world)
    registration, key = env.register()
    assert env.hook("bitbucket", GITHUB_DEPLOY, registration, key).status_code == 404
    assert env.hook("github", {"nothing": 1}, registration, key).status_code == 422
    assert env.hook("github", None, registration, key, raw=b"[1]").status_code == 422
    assert env.indexer.items == []
def test_a_registration_of_another_tenant_cannot_write_into_this_tenant(world) -> None:
    env = Env(world)
    reg_a, _ = env.register("a")
    reg_b, key_b = env.register("b")
    assert env.hook("github", GITHUB_DEPLOY, reg_a, key_b).status_code == 401  # b's key against a's registration
    assert env.hook("github", GITHUB_DEPLOY, reg_b, key_b).status_code == 202
    assert env.indexer.items[-1][1][TENANT_FIELD] == world.tenant_ids["b"]
    assert len(env.audit("a")) == 1 and env.audit("b") == []
def test_suspended_tenant_webhook_is_403_after_a_valid_signature(world) -> None:
    env = Env(world)
    registration, key = env.register()
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = env.hook("github", GITHUB_DEPLOY, registration, key)
    assert resp.status_code == 403 and env.indexer.items == []
    assert env.hook("github", GITHUB_DEPLOY, registration, key, signature=BAD_SIGNATURE).status_code == 401
def test_webhook_without_observability_storage_is_503(world) -> None:
    env = Env(world)
    registration, key = env.register()
    world.client.app.dependency_overrides.pop(get_delivery_indexer)
    resp = env.hook("github", GITHUB_DEPLOY, registration, key)
    assert resp.status_code == 503 and resp.json()["detail"]["code"] == "observability_unavailable"
def test_new_operations_are_in_the_openapi_document(world) -> None:
    paths = world.client.app.openapi()["paths"]
    expected = {"/v1/observability/" + n: "get" for n in
                ("resources", "health", "metrics", "logs", "traces", "streams", "quality", "lineage")}
    expected.update({"/v1/delivery/runs": "get", "/v1/delivery/dora": "get", "/v1/security/findings": "get",
                     "/v1/security/findings/import": "post", "/v1/hooks/delivery/{source}": "post"})
    for path, method in expected.items():
        assert method in paths[path], path
