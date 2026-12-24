from __future__ import annotations
import io
import json
import urllib.error
import pytest
from dpe_api.incidents import alert_signal
from dpe_obs import es_http
from dpe_obs.alerts import DegradedAlertSource, KibanaAlertSource, alert_source_from_environment
from dpe_obs.backend import build_backend
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.es_http import HttpElasticsearch, HttpKibana, ObservabilityHttpError, build_clients, configured_url
from dpe_obs.registration import DataObsRegistrationClient
from dpe_worker.scheduled_main import build_scheduled_tasks
from dpe_store import InMemoryRepository
ENV = {"DPE_ELASTICSEARCH_URL": "https://es.example.invalid:9200", "DPE_KIBANA_URL": "https://kb.example.invalid:5601",
       "DPE_ELASTICSEARCH_API_KEY_ENV": "MY_KEY", "MY_KEY": "key-value-123"}
class FakeResponse:
    def __init__(self, status: int, body: object = None) -> None:
        self.status, self._raw = status, json.dumps(body).encode() if body is not None else b""
    def read(self, n: int = -1) -> bytes:
        return self._raw
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
class FakeOpener:
    """Answers by (method, path) from ``script``; records every request."""
    def __init__(self, script: dict) -> None:
        self.script, self.calls = script, []
    def open(self, request, timeout):
        key = (request.get_method(), "/" + request.full_url.split("/", 3)[3])
        self.calls.append((key, dict(request.header_items()), json.loads(request.data) if request.data else None))
        answer = self.script.get(key, FakeResponse(200, {}))
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "x", {}, io.BytesIO(b"secret-body-key-value-123"))
        return answer
@pytest.fixture
def opener(monkeypatch):
    fake = FakeOpener({})
    monkeypatch.setattr(es_http, "_OPENER", fake)
    return fake
def test_https_is_required_outside_dev_mode():
    assert configured_url("DPE_ELASTICSEARCH_URL", {"DPE_ELASTICSEARCH_URL": "http://es:9200"}) is None
    assert configured_url("DPE_ELASTICSEARCH_URL", {"DPE_ELASTICSEARCH_URL": "http://es:9200", "DPE_DEV_MODE": "true"})
    assert build_clients({**ENV, "DPE_KIBANA_URL": "http://kb:5601"}) is None
    assert build_clients(ENV) is not None
def test_version_probe_never_sends_key_over_http(opener):
    env = {**ENV, "DPE_ELASTICSEARCH_URL": "http://es.example.invalid:9200"}
    status = es_http.environment_version_status(env)
    assert status.status == "degraded"
    assert opener.calls == []
def test_api_key_comes_from_named_variable_and_errors_hide_the_body(opener):
    es = HttpElasticsearch("https://es.example.invalid:9200", ENV)
    es.put_role("r", {"a": 1})
    (key, headers, body), = opener.calls
    assert key == ("PUT", "/_security/role/r") and body == {"a": 1}
    assert headers["Authorization"] == "ApiKey key-value-123"
    opener.script[("PUT", "/_security/role_mapping/r")] = 403
    with pytest.raises(ObservabilityHttpError) as err:
        es.put_role_mapping("r", {})
    assert "key-value-123" not in str(err.value) and "secret-body" not in str(err.value)
def test_path_segments_are_quoted(opener):
    HttpElasticsearch("https://es.example.invalid:9200", ENV).put_role("a/../b", {})
    assert opener.calls[0][0][1] == "/_security/role/a%2F..%2Fb"
def test_redirects_are_not_followed():
    assert es_http._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other") is None
def test_data_stream_is_created_only_when_missing(opener):
    es = HttpElasticsearch("https://es.example.invalid:9200", ENV)
    es.ensure_data_stream("dataobs-t-logs-default")
    assert [c[0][0] for c in opener.calls] == ["GET"]
    opener.calls.clear()
    opener.script[("GET", "/_data_stream/dataobs-t-logs-default")] = 404
    es.ensure_data_stream("dataobs-t-logs-default")
    assert [c[0][0] for c in opener.calls] == ["GET", "PUT"]
def test_kibana_upsert_updates_then_creates_and_sends_xsrf(opener):
    kb = HttpKibana("https://kb.example.invalid:5601", ENV)
    kb.put_webhook_connector("dpe-t", "c1", {"name": "n", "connector_type_id": ".webhook", "config": {}})
    (key, headers, body), = opener.calls
    assert key == ("PUT", "/s/dpe-t/api/actions/connector/c1") and "connector_type_id" not in body
    assert headers["Kbn-xsrf"] == "true"
    opener.calls.clear()
    opener.script[("PUT", "/s/dpe-t/api/alerting/rule/r1")] = 404
    kb.put_alert_rule("dpe-t", "r1", {"name": "n", "rule_type_id": "x", "consumer": "alerts", "tags": ["t"]})
    assert [(c[0][0], "rule_type_id" in c[2]) for c in opener.calls] == [("PUT", False), ("POST", True)]
def test_alert_source_and_backend_follow_the_setting():
    assert isinstance(alert_source_from_environment(ENV), KibanaAlertSource)
    assert alert_source_from_environment({**ENV, "DPE_OBSERVABILITY_BACKEND": "dataobs"}) is None
    assert alert_source_from_environment({}) is None
    repo = InMemoryRepository()
    backend = build_backend(ENV, lambda c: repo.for_tenant(c).platform_resources)
    assert isinstance(backend, ElasticsearchBackend)
    assert build_backend({}, lambda c: None) is None
    class T:
        def post(self, path, payload, timeout): ...
    assert isinstance(build_backend({"DPE_OBSERVABILITY_BACKEND": "dataobs"}, dataobs_transport=T()),
                      DataObsRegistrationClient)
def test_api_and_scheduled_worker_build_the_alert_source_from_the_environment(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    alert_signal._environment_source.clear()
    assert isinstance(alert_signal.get_alert_source(), KibanaAlertSource)
    assert isinstance(build_scheduled_tasks(InMemoryRepository()).alert_source, KibanaAlertSource)
    monkeypatch.delenv("DPE_ELASTICSEARCH_URL")
    alert_signal._environment_source.clear()
    assert isinstance(alert_signal.get_alert_source(), DegradedAlertSource)
    assert build_scheduled_tasks(InMemoryRepository()).alert_source is None
    alert_signal._environment_source.clear()
# --- bundled mode: mode setting, CA bundle, key file ---------------------------------------------------------------
def test_mode_setting_defaults_to_external_and_rejects_unknown_without_echo():
    from dpe_obs.backend import elasticsearch_mode, validate_observability_settings
    assert elasticsearch_mode({}) == "external"
    assert elasticsearch_mode({"DPE_ELASTICSEARCH_MODE": " Bundled "}) == "bundled"
    with pytest.raises(ValueError, match="DPE_ELASTICSEARCH_MODE") as err:
        elasticsearch_mode({"DPE_ELASTICSEARCH_MODE": "sneaky-value"})
    assert "sneaky-value" not in str(err.value)
    with pytest.raises(ValueError, match="DPE_OBSERVABILITY_BACKEND"):
        validate_observability_settings({"DPE_OBSERVABILITY_BACKEND": "grafana"})
    validate_observability_settings({"DPE_ELASTICSEARCH_MODE": "bundled"})
def test_ca_bundle_builds_a_verifying_context_and_no_bundle_uses_the_default(monkeypatch):
    import ssl
    seen = []
    real = ssl.create_default_context
    monkeypatch.setattr(es_http.ssl, "create_default_context", lambda **kw: seen.append(kw) or real())
    assert es_http._opener_for({}) is es_http._OPENER
    opener = es_http._opener_for({"DPE_ELASTICSEARCH_CA_BUNDLE": "/etc/dpe/ca.pem"})
    assert seen == [{"cafile": "/etc/dpe/ca.pem"}] and opener is not es_http._OPENER
    assert any(isinstance(h, es_http._NoRedirect) for h in opener.handlers)
def test_missing_ca_bundle_file_fails_the_call_not_the_check(tmp_path):
    env = {**ENV, "DPE_ELASTICSEARCH_CA_BUNDLE": str(tmp_path / "missing.pem")}
    with pytest.raises(OSError):
        HttpElasticsearch("https://es.example.invalid:9200", env).info()
def test_api_key_comes_from_the_file_when_the_variable_is_empty(opener, tmp_path):
    key_file = tmp_path / "key"
    key_file.write_text("file-key-value-777\n")
    env = {"DPE_ELASTICSEARCH_URL": "https://es.example.invalid:9200", "DPE_ELASTICSEARCH_API_KEY_ENV": "MY_KEY",
           "MY_KEY": "", "DPE_ELASTICSEARCH_API_KEY_FILE": str(key_file)}
    HttpElasticsearch("https://es.example.invalid:9200", env).info()
    assert opener.calls[0][1]["Authorization"] == "ApiKey file-key-value-777"
    HttpElasticsearch("https://es.example.invalid:9200", {**env, "MY_KEY": "env-key"}).info()
    assert opener.calls[1][1]["Authorization"] == "ApiKey env-key"  # the variable wins
    HttpElasticsearch("https://es.example.invalid:9200", {**env, "DPE_ELASTICSEARCH_API_KEY_FILE": "/nonexistent"}).info()
    assert "Authorization" not in opener.calls[2][1]
def test_collector_requires_https_with_an_api_key_unless_dev_mode():
    from dpe.tenancy import Role, TenantContext, TenantStatus
    from dpe_obs.collector import render_elasticsearch_collector_config
    from dpe_store.models import SecretRef
    tenant = "aaaaaaaa-0000-4000-8000-000000000001"
    ctx = TenantContext(tenant_id=tenant, user_id="u1", role=Role.admin, tenant_status=TenantStatus.active)
    ref = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{tenant}/es-key", scope=tenant)
    with pytest.raises(ValueError, match="https"):
        render_elasticsearch_collector_config(ctx, "p", "e", "c", "http://es.example.com:9200", ref, environ={})
    text = render_elasticsearch_collector_config(ctx, "p", "e", "c", "http://es.local:9200", ref,
                                                 environ={"DPE_DEV_MODE": "true"})
    assert "http://es.local:9200" in text and "tls:" not in text
    text = render_elasticsearch_collector_config(ctx, "p", "e", "c", "https://es.example.com:9200", ref,
                                                 ca_file="/etc/dpe/ca.pem", environ={})
    assert "ca_file: \"/etc/dpe/ca.pem\"" in text and "${env:DPE_ES_API_KEY}" in text
    with pytest.raises(ValueError, match="ca_file"):
        render_elasticsearch_collector_config(ctx, "p", "e", "c", "https://es.example.com", ref,
                                              ca_file="relative\nx: y", environ={})
