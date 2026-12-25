"""HttpKibana SRE writes against a fake HTTP server (a real socket, dev mode http): SLOs, alert rules, anomaly
detection jobs and their deletes."""
from __future__ import annotations
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest
from dpe_obs.es_http import HttpKibana, ObservabilityHttpError, build_clients
KEY = "key-value-123"
class _Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, object]] = []
        self.script: dict[tuple[str, str], tuple[int, dict | None, dict]] = {}
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else None
                outer.requests.append((self.command, self.path, dict(self.headers), body))
                status, payload, headers = outer.script.get((self.command, self.path), (200, {}, {}))
                data = json.dumps(payload or {"leaked": "response-body-secret"}).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_PUT = do_POST = do_DELETE = _serve
            def log_message(self, *args):
                return None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.02), daemon=True).start()
    def calls(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _, _ in self.requests]
@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = _Server()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()
@pytest.fixture
def clients(server):
    env = {"DPE_ELASTICSEARCH_URL": server.url, "DPE_KIBANA_URL": server.url, "DPE_DEV_MODE": "true",
           "DPE_ELASTICSEARCH_API_KEY_ENV": "K", "K": KEY}
    return build_clients(env)[1]
SLO_BODY = {"id": "dpe-abc", "name": "n", "objective": {"target": 0.99}, "tags": ["dpe"]}
def test_put_slo_updates_then_creates_on_404(server, clients):
    server.script[("PUT", "/s/dpe-t/api/observability/slos/slo-1")] = (404, {}, {})
    clients.put_slo("dpe-t", "slo-1", SLO_BODY)
    assert server.calls() == [("PUT", "/s/dpe-t/api/observability/slos/slo-1"),
                              ("POST", "/s/dpe-t/api/observability/slos")]
    update, create = server.requests[0], server.requests[1]
    assert "id" not in update[3] and create[3]["id"] == "slo-1"
    headers = {k.lower(): v for k, v in update[2].items()}
    assert headers["kbn-xsrf"] == "true" and headers["authorization"] == f"ApiKey {KEY}"
def test_put_slo_only_updates_an_existing_slo(server, clients):
    clients.put_slo("dpe-t", "slo-1", SLO_BODY)
    assert server.calls() == [("PUT", "/s/dpe-t/api/observability/slos/slo-1")]
def test_alert_rule_create_drops_the_id_and_delete_tolerates_404(server, clients):
    server.script[("PUT", "/s/dpe-t/api/alerting/rule/r1")] = (404, {}, {})
    clients.put_alert_rule("dpe-t", "r1", {"id": "r1", "name": "n", "rule_type_id": "x", "consumer": "alerts"})
    assert [c[0] for c in server.calls()] == ["PUT", "POST"] and "id" not in server.requests[1][3]
    server.script[("DELETE", "/s/dpe-t/api/alerting/rule/r1")] = (404, {}, {})
    clients.delete_alert_rule("dpe-t", "r1")
    assert server.calls()[-1] == ("DELETE", "/s/dpe-t/api/alerting/rule/r1")
def test_delete_slo_goes_to_the_space_and_tolerates_404(server, clients):
    server.script[("DELETE", "/s/dpe-t/api/observability/slos/slo-1")] = (404, {}, {})
    clients.delete_slo("dpe-t", "slo-1")
    assert server.calls() == [("DELETE", "/s/dpe-t/api/observability/slos/slo-1")]
JOB = {"job_id": "t-lag", "groups": ["t"], "analysis_config": {"bucket_span": "15m"},
       "data_description": {"time_field": "@timestamp"},
       "datafeed_config": {"datafeed_id": "datafeed-t-lag", "indices": ["dataobs-t-metrics-*"],
                           "query": {"bool": {"filter": [{"term": {"dpe.tenant": "t"}}]}}}}
def test_put_ml_job_creates_job_and_datafeed_then_opens_and_starts(server, clients):
    server.script[("GET", "/_ml/anomaly_detectors/t-lag")] = (404, {}, {})
    clients.put_ml_job("dpe-t", "t-lag", JOB)
    assert server.calls() == [("GET", "/_ml/anomaly_detectors/t-lag"), ("PUT", "/_ml/anomaly_detectors/t-lag"),
                              ("PUT", "/_ml/datafeeds/datafeed-t-lag"), ("POST", "/_ml/anomaly_detectors/t-lag/_open"),
                              ("POST", "/_ml/datafeeds/datafeed-t-lag/_start")]
    job, feed = server.requests[1][3], server.requests[2][3]
    assert "datafeed_config" not in job and "job_id" not in job and job["groups"] == ["t"]
    assert feed["job_id"] == "t-lag" and feed["indices"] == ["dataobs-t-metrics-*"] and "datafeed_id" not in feed
def test_put_ml_job_replaces_an_existing_job(server, clients):
    clients.put_ml_job("dpe-t", "t-lag", JOB)
    assert server.calls()[:3] == [("GET", "/_ml/anomaly_detectors/t-lag"),
                                  ("DELETE", "/_ml/datafeeds/datafeed-t-lag?force=true"),
                                  ("DELETE", "/_ml/anomaly_detectors/t-lag?force=true&wait_for_completion=true")]
    assert ("PUT", "/_ml/anomaly_detectors/t-lag") in server.calls()
def test_an_already_started_datafeed_is_not_an_error(server, clients):
    server.script[("GET", "/_ml/anomaly_detectors/t-lag")] = (404, {}, {})
    server.script[("POST", "/_ml/datafeeds/datafeed-t-lag/_start")] = (409, {}, {})
    clients.put_ml_job("dpe-t", "t-lag", JOB)
def test_delete_ml_job_removes_the_datafeed_first(server, clients):
    server.script[("DELETE", "/_ml/datafeeds/datafeed-t-lag?force=true")] = (404, {}, {})
    clients.delete_ml_job("dpe-t", "t-lag")
    assert server.calls() == [("DELETE", "/_ml/datafeeds/datafeed-t-lag?force=true"),
                              ("DELETE", "/_ml/anomaly_detectors/t-lag?force=true&wait_for_completion=true")]
def test_ids_are_one_path_segment_each(server, clients):
    clients.delete_slo("dpe-t", "a/../b")
    assert server.calls() == [("DELETE", "/s/dpe-t/api/observability/slos/a%2F..%2Fb")]
def test_errors_carry_only_the_status_and_redirects_are_not_followed(server, clients):
    server.script[("DELETE", "/s/dpe-t/api/observability/slos/x")] = (500, {"detail": "response-body-secret"}, {})
    with pytest.raises(ObservabilityHttpError) as err:
        clients.delete_slo("dpe-t", "x")
    assert "response-body-secret" not in str(err.value) and KEY not in str(err.value) and err.value.status == 500
    server.script[("DELETE", "/s/dpe-t/api/observability/slos/y")] = (302, {}, {"Location": server.url + "/elsewhere"})
    with pytest.raises(ObservabilityHttpError):
        clients.delete_slo("dpe-t", "y")
    assert ("DELETE", "/elsewhere") not in server.calls()
def test_ml_without_an_elasticsearch_client_raises_without_any_request(server):
    kibana = HttpKibana(server.url, {"DPE_DEV_MODE": "true"})
    with pytest.raises(RuntimeError):
        kibana.put_ml_job("dpe-t", "t-lag", JOB)
    assert server.requests == []
def test_https_is_still_required_outside_dev_mode(server):
    assert build_clients({"DPE_ELASTICSEARCH_URL": server.url, "DPE_KIBANA_URL": server.url}) is None
