from __future__ import annotations
import json
import yaml
import pytest
from dpe.secrets import SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_obs.backend import observability_backend, status_document
from dpe_obs.collector import render_collector_config, render_elasticsearch_collector_config
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.license import LicenseStatus
from dpe_obs.query import KINDS
from dpe_obs.registration import ResourceRegistration
from dpe_obs.sre.management import AlertRuleSpec
from dpe_obs.version import evaluate_versions
from dpe_store import InMemoryRepository
from dpe_store.models import SecretRef
TENANT_A = "aaaaaaaa-0000-4000-8000-000000000001"
TENANT_B = "bbbbbbbb-0000-4000-8000-000000000002"
def ctx(tenant: str = TENANT_A, status: TenantStatus = TenantStatus.active) -> TenantContext:
    return TenantContext(tenant_id=tenant, user_id="u1", role=Role.admin, tenant_status=status)
class FakeEs:
    def __init__(self) -> None:
        self.templates, self.streams, self.roles, self.mappings = {}, set(), {}, {}
        self.fail = False
    def put_index_template(self, name, body):
        if self.fail:
            raise RuntimeError("boom ApiKey abc123")
        self.templates[name] = body
    def ensure_data_stream(self, name):
        self.streams.add(name)
    def put_role(self, name, body):
        self.roles[name] = body
    def put_role_mapping(self, name, body):
        self.mappings[name] = body
class FakeKibana:
    def __init__(self) -> None:
        self.spaces, self.connectors, self.rules = {}, {}, {}
    def ensure_space(self, space_id, body):
        self.spaces[space_id] = body
    def put_webhook_connector(self, space_id, connector_id, body):
        self.connectors[(space_id, connector_id)] = body
    def put_alert_rule(self, space_id, rule_id, body):
        self.rules[(space_id, rule_id)] = body
class FakeKeyBackend:
    def __init__(self, value: str) -> None:
        self.value = value
    def fetch(self, name: str) -> str:
        return self.value
def make(repo=None):
    es, kibana = FakeEs(), FakeKibana()
    repo = repo or InMemoryRepository()
    backend = ElasticsearchBackend(es, kibana, lambda c: repo.for_tenant(c).platform_resources)
    return backend, es, kibana, repo
def tenant_repo(repo, tenant):
    return repo.platform.tenants.create("x", tenant_id=tenant)
# --- setting and status ----------------------------------------------------------------------------------------
def test_backend_setting_defaults_to_elasticsearch_and_rejects_unknown():
    assert observability_backend({}) == "elasticsearch"
    assert observability_backend({"DPE_OBSERVABILITY_BACKEND": "DataObs"}) == "dataobs"
    with pytest.raises(ValueError):
        observability_backend({"DPE_OBSERVABILITY_BACKEND": "grafana"})
def test_status_document_elasticsearch_has_no_quality_lineage_pipelines():
    trial = LicenseStatus(type="trial", status="active", expires_at="2030-01-01T00:00:00Z")
    doc = status_document("elasticsearch", evaluate_versions("9.6.0", "9.6.1"), trial)
    assert doc == {"backend": "elasticsearch", "version": "9.6.0", "status": "ok",
                   "capabilities": {"quality": False, "lineage": False, "pipelines": False, "slo": True,
                                    "alerting": True, "anomaly": True},
                   "mode": "external", "pilot_only": False, "capability_reasons": {}, "reason": None,
                   "license": {"type": "trial", "status": "active", "expires_at": "2030-01-01T00:00:00Z"}}
def test_status_document_gates_everything_below_96():
    doc = status_document("dataobs", evaluate_versions("9.5.2", "9.6.0"))
    assert doc["status"] == "unsupported_version" and doc["version"] == "9.5.2"
    assert not any(doc["capabilities"].values())
def test_status_document_dataobs_enables_all_when_ok():
    trial = LicenseStatus(type="trial", status="active")
    assert all(status_document("dataobs", evaluate_versions("9.6.0", "9.6.0"), trial)["capabilities"].values())
# --- tenant setup ----------------------------------------------------------------------------------------------
def test_setup_creates_templates_streams_space_roles_and_records_resources():
    backend, es, kibana, repo = make()
    tenant_repo(repo, TENANT_A)
    recorded = backend.setup_tenant(ctx())
    assert f"dataobs-{TENANT_A}-logs" in es.templates
    assert es.templates[f"dataobs-{TENANT_A}-logs"]["index_patterns"] == [f"dataobs-{TENANT_A}-logs-*"]
    assert "data_stream" in es.templates[f"dataobs-{TENANT_A}-metrics"]
    assert "data_stream" not in es.templates[f"dataobs-{TENANT_A}-delivery"]
    assert es.streams == {f"dataobs-{TENANT_A}-{k}-default" for k in ("metrics", "logs", "traces")}
    assert list(kibana.spaces) == [f"dpe-{TENANT_A}"]
    reader = es.roles[f"dpe-{TENANT_A}-reader"]
    assert json.loads(reader["indices"][0]["query"]) == {"term": {"dpe.tenant": TENANT_A}}
    assert reader["indices"][0]["names"] == [f"dataobs-{TENANT_A}-*"]
    assert reader["applications"][0]["resources"] == [f"space:dpe-{TENANT_A}"]
    stored = repo.for_tenant(ctx()).platform_resources.list("observability")
    assert {r.external_id for r in stored} == set(recorded)
    assert all(r.tenant_id == TENANT_A and r.provider_id == "elasticsearch" for r in stored)
def test_setup_is_idempotent():
    backend, es, kibana, repo = make()
    tenant_repo(repo, TENANT_A)
    backend.setup_tenant(ctx())
    snapshot = (json.dumps(es.templates, sort_keys=True), set(es.streams), json.dumps(es.roles, sort_keys=True),
                json.dumps(kibana.spaces, sort_keys=True))
    count = len(repo.for_tenant(ctx()).platform_resources.list())
    backend.setup_tenant(ctx())
    assert (json.dumps(es.templates, sort_keys=True), set(es.streams), json.dumps(es.roles, sort_keys=True),
            json.dumps(kibana.spaces, sort_keys=True)) == snapshot
    assert len(repo.for_tenant(ctx()).platform_resources.list()) == count
def test_every_setup_call_names_only_the_calling_tenant():
    backend, es, kibana, repo = make()
    tenant_repo(repo, TENANT_A)
    tenant_repo(repo, TENANT_B)
    backend.setup_tenant(ctx(TENANT_A))
    backend.setup_tenant(ctx(TENANT_B))
    for tenant, other in ((TENANT_A, TENANT_B), (TENANT_B, TENANT_A)):
        names = [n for n in (*es.templates, *es.streams, *es.roles, *es.mappings, *kibana.spaces) if tenant in n]
        assert len(names) == len(KINDS) + 3 + 1 + 2 + 1
        for name, body in {**es.templates, **es.roles, **es.mappings}.items():
            if tenant in name:
                assert other not in name and other not in json.dumps(body)
    assert len(repo.for_tenant(ctx(TENANT_A)).platform_resources.list()) == len(
        repo.for_tenant(ctx(TENANT_B)).platform_resources.list())
    assert all(r.tenant_id == TENANT_A for r in repo.for_tenant(ctx(TENANT_A)).platform_resources.list())
def test_template_pins_tenant_with_constant_keyword():
    backend, es, _, repo = make()
    tenant_repo(repo, TENANT_A)
    backend.setup_tenant(ctx())
    props = es.templates[f"dataobs-{TENANT_A}-logs"]["template"]["mappings"]["properties"]
    assert props["dpe.tenant"] == {"type": "constant_keyword", "value": TENANT_A}
def test_suspended_tenant_cannot_be_set_up():
    backend, es, kibana, repo = make()
    with pytest.raises(PermissionError):
        backend.setup_tenant(ctx(status=TenantStatus.suspended))
    assert not es.templates and not kibana.spaces
def test_invalid_tenant_id_is_refused():
    backend, es, _, _ = make()
    with pytest.raises(ValueError):
        backend.setup_tenant(ctx("A/../b"))
    assert not es.templates
def test_register_resources_never_raises_and_redacts_failures(caplog):
    backend, es, _, repo = make()
    tenant_repo(repo, TENANT_A)
    es.fail = True
    result = backend.register_resources(ctx(), "p", "e", [ResourceRegistration(
        resource_id="r1", component="broker", component_type="streaming")])
    assert result.failed == ["r1"] and result.registered == []
    assert "abc123" not in caplog.text
    es.fail = False
    ok = backend.register_resources(ctx(), "p", "e", [ResourceRegistration(
        resource_id="r1", component="broker", component_type="streaming")])
    assert ok.registered == ["r1"]
# --- incident rules --------------------------------------------------------------------------------------------
def rule_spec() -> AlertRuleSpec:
    return AlertRuleSpec(id="cpu-high", name="CPU saturation", metric="cpu", threshold=90, severity="high",
                         resource_id="res-1")
def test_incident_rule_sends_only_a_signal_and_keeps_the_token_in_connector_secrets():
    backend, _, kibana, repo = make()
    tenant_repo(repo, TENANT_A)
    ref = SecretRef(backend="env", name="HOOK_KEY", scope=TENANT_A)
    resolver = SecretResolver({"env": FakeKeyBackend("test-only-signal-token")}, dev_mode=True)
    rule_id = backend.ensure_incident_rule(ctx(), rule_spec(), "https://dpe.example.com/", "reg-1", ref, resolver,
                                           environment_id="env-1")
    assert rule_id == f"{TENANT_A}-cpu-high"
    (space, _), rule = next(iter(kibana.rules.items()))
    assert space == f"dpe-{TENANT_A}"
    assert {"term": {"dpe.tenant": TENANT_A}} in rule["params"]["query"]["bool"]["filter"]
    assert rule["params"]["index"] == f"dataobs-{TENANT_A}-metrics-*"
    assert {TENANT_A, "severity:high", "resource:res-1", "environment:env-1"} <= set(rule["tags"])
    assert {json.dumps(a["params"]["body"]) for a in rule["actions"]} == {json.dumps(json.dumps(
        {"rule_id": rule_id}, separators=(",", ":")))}
    (cspace, _), connector = next(iter(kibana.connectors.items()))
    assert cspace == space and connector["connector_type_id"] == ".webhook"
    assert connector["config"]["url"] == "https://dpe.example.com/v1/hooks/kibana/alerts"
    assert connector["config"]["headers"]["X-DPE-Registration"] == "reg-1"
    assert connector["secrets"] == {"secretHeaders": {"X-DPE-Token": "test-only-signal-token"}}
    assert "test-only-signal-token" not in str(connector["config"]) + str(kibana.rules)
    stored = repo.for_tenant(ctx()).platform_resources.list()
    assert "test-only-signal-token" not in str([r.model_dump() for r in stored])
def test_incident_rule_refuses_foreign_scope_suspended_and_bad_inputs():
    backend, _, kibana, _ = make()
    resolver = SecretResolver({"env": FakeKeyBackend("k")}, dev_mode=True)
    foreign = SecretRef(backend="env", name="HOOK_KEY", scope=TENANT_B)
    own = SecretRef(backend="env", name="HOOK_KEY", scope=TENANT_A)
    with pytest.raises(ValueError):
        backend.ensure_incident_rule(ctx(), rule_spec(), "https://dpe.example.com", "reg-1", foreign, resolver)
    with pytest.raises(PermissionError):
        backend.ensure_incident_rule(ctx(status=TenantStatus.suspended), rule_spec(), "https://dpe.example.com",
                                     "reg-1", own, resolver)
    with pytest.raises(ValueError):
        backend.ensure_incident_rule(ctx(), rule_spec(), "http://dpe.example.com", "reg-1", own, resolver)
    with pytest.raises(ValueError):
        backend.ensure_incident_rule(ctx(), rule_spec(), "https://dpe.example.com", "reg-1", own, resolver,
                                     environment_id="bad id")
    assert not kibana.rules and not kibana.connectors
# --- collector -------------------------------------------------------------------------------------------------
def test_elasticsearch_collector_config_has_attributes_no_secret_and_tenant_streams():
    ref = SecretRef(backend="env", name="ES_KEY_NAME", scope=TENANT_A)
    text = render_elasticsearch_collector_config(ctx(), "proj", "prod", "broker", "https://es.example.com:9200", ref)
    cfg = yaml.safe_load(text)
    attrs = {a["key"]: a["value"] for a in cfg["processors"]["resource/dpe"]["attributes"]}
    assert attrs == {"dpe.tenant": TENANT_A, "dpe.project": "proj", "dpe.environment": "prod",
                     "dpe.component": "broker"}
    exporter = cfg["exporters"]["elasticsearch"]
    assert exporter["api_key"] == "${env:DPE_ES_API_KEY}"
    assert exporter["logs_index"] == f"dataobs-{TENANT_A}-logs-default"
    assert exporter["endpoints"] == ["https://es.example.com:9200"]
    assert "ES_KEY_NAME" not in text
    for pipeline in cfg["service"]["pipelines"].values():
        assert pipeline["exporters"] == ["elasticsearch"] and pipeline["processors"] == ["resource/dpe"]
def test_elasticsearch_collector_refuses_foreign_scope_and_bad_input():
    foreign = SecretRef(backend="env", name="K", scope=TENANT_B)
    own = SecretRef(backend="env", name="K", scope=TENANT_A)
    with pytest.raises(ValueError):
        render_elasticsearch_collector_config(ctx(), "p", "e", "c", "https://es.example.com", foreign)
    with pytest.raises(ValueError):
        render_elasticsearch_collector_config(ctx(), "p", "e", "c", "https://es.example.com\nx: y", own)
    with pytest.raises(ValueError):
        render_elasticsearch_collector_config(ctx(), "p", "e", "c", "https://es.example.com", own, "lower-case")
def test_dataobs_collector_still_renders():
    cfg = yaml.safe_load(render_collector_config(ctx(), "p", "e", "c", "https://dataobs.example.com:4318"))
    assert "otlphttp/dataobs" in cfg["exporters"]

def test_aws_secret_refs_must_be_in_the_tenant_namespace():
    bad = SecretRef(backend="aws-secretsmanager", name="dpe/other/key", scope=TENANT_A)
    good = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{TENANT_A}/es-key", scope=TENANT_A)
    with pytest.raises(ValueError):
        render_elasticsearch_collector_config(ctx(), "p", "e", "c", "https://es.example.com", bad)
    rendered = render_elasticsearch_collector_config(ctx(), "p", "e", "c", "https://es.example.com", good)
    assert "elasticsearch" in rendered
    backend, _, kibana, _ = make()
    with pytest.raises(ValueError):
        backend.ensure_incident_rule(ctx(), rule_spec(), "https://dpe.example.com", "reg-1", bad,
                                     SecretResolver({}, dev_mode=True))
    assert not kibana.rules
