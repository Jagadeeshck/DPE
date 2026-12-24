"""Kibana alert rules created by the Elasticsearch backend call the existing signed incident webhook."""
from __future__ import annotations
import json
from dpe.secrets import SecretResolver
from dpe.tenancy import Role, TenantContext
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.sre.management import AlertRuleSpec
from dpe_store.models import SecretRef
from incident_helpers import BACKEND, admin_ctx, register
class _Es:
    def __getattr__(self, name):
        return lambda *a, **k: None
class _Kibana(_Es):
    def __init__(self) -> None:
        self.connectors: dict[str, dict] = {}
        self.rules: dict[str, dict] = {}
    def put_webhook_connector(self, space_id, connector_id, body):
        self.connectors[connector_id] = body
    def put_alert_rule(self, space_id, rule_id, body):
        self.rules[rule_id] = body
def _deliver(world, tenant: str, spec_id: str = "cpu-high"):
    reg, key = register(world, world.backend, tenant)
    kibana = _Kibana()
    repo = world.repo
    backend = ElasticsearchBackend(_Es(), kibana, lambda c: repo.for_tenant(c).platform_resources)
    ref = SecretRef(backend=BACKEND, name=f"dpe/tenants/{world.tenant_ids[tenant]}/dataobs-hook", scope=world.tenant_ids[tenant])
    ctx = admin_ctx(world, tenant)
    spec = AlertRuleSpec(id=spec_id, name="CPU saturation", metric="cpu", threshold=90, severity="high")
    backend.ensure_incident_rule(ctx, spec, "http://testserver", reg, ref, SecretResolver({BACKEND: world.backend}))
    connector = next(iter(kibana.connectors.values()))
    body = next(iter(kibana.rules.values()))["actions"][0]["params"]["body"]
    return connector["config"]["headers"], body.encode(), key
def _post(world, headers, body):
    return world.client.post("/v1/hooks/dataobs/incidents", content=body, headers=headers)
def test_kibana_action_is_accepted_and_creates_incident_for_the_tenant_only(world) -> None:
    headers, body, _ = _deliver(world, "a")
    resp = _post(world, headers, body)
    assert resp.status_code == 202, resp.text
    assert resp.json()["severity"] == "high" and resp.json()["title"] == "CPU saturation"
    assert len(world.repo.for_tenant(admin_ctx(world, "a")).incidents.list()) == 1
    assert world.repo.for_tenant(admin_ctx(world, "b")).incidents.list() == []
    assert _post(world, headers, body).json()["id"] == resp.json()["id"]
def test_tampered_body_and_missing_or_wrong_signature_are_401(world) -> None:
    headers, body, _ = _deliver(world, "a")
    tampered = json.dumps({**json.loads(body), "severity": "critical"}).encode()
    assert _post(world, headers, tampered).status_code == 401
    assert _post(world, {**headers, "X-DPE-Signature": "sha256=" + "0" * 64}, body).status_code == 401
    unsigned = {k: v for k, v in headers.items() if k != "X-DPE-Signature"}
    assert _post(world, unsigned, body).status_code == 401
    assert world.repo.for_tenant(admin_ctx(world, "a")).incidents.list() == []
def test_another_tenants_registration_cannot_carry_this_tenants_signature(world) -> None:
    headers, body, _ = _deliver(world, "a")
    reg_b, _ = register(world, world.backend, "b")
    resp = _post(world, {**headers, "X-DPE-Registration": reg_b}, body)
    assert resp.status_code == 401
    assert world.repo.for_tenant(admin_ctx(world, "b")).incidents.list() == []
