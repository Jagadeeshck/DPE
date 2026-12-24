"""Kibana alert rules signal DPE; DPE verifies the signal and pulls the alerts itself (signal, then verify by pull)."""
from __future__ import annotations
import json
from datetime import datetime, timezone
import pytest
from dpe.secrets import SecretResolver
from dpe_api.incidents import alert_signal
from dpe_api.incidents.alert_signal import get_alert_source
from dpe_obs.alerts import DegradedAlertSource, KibanaAlertSource, build_alert_search
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.signal_token import signal_token_ref
from dpe_obs.sre.management import AlertRuleSpec
from dpe_obs.version import evaluate_versions
from dpe_worker.scheduled_main import alert_poll_interval, build_scheduled_tasks
from incident_helpers import BACKEND, admin_ctx, register
OK = evaluate_versions("9.6.0", "9.6.0")
class FakeAlertsEs:
    """Returns every stored alert document whatever the query says, so DPE's own checks are exercised."""
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self.calls: list[dict] = []
    def search(self, *, index, body, request_timeout):
        self.calls.append({"index": index, "body": body})
        return {"hits": {"hits": [{"_source": d} for d in self.docs]}}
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
def alert_doc(world, tenant: str, rule: str, uuid: str, status: str = "active", name: str = "CPU saturation",
              severity: str = "high") -> dict:
    tid = world.tenant_ids[tenant]
    tags = ["dpe", tid, f"severity:{severity}", "resource:res-1"]
    return {"@timestamp": datetime.now(timezone.utc).isoformat(), "kibana": {
        "space_ids": [f"dpe-{tid}"],
        "alert": {"uuid": uuid, "status": status,
                  "rule": {"uuid": f"{tid}-{rule}", "name": name, "tags": tags}}}}
@pytest.fixture
def es(world):
    fake = FakeAlertsEs()
    world.client.app.dependency_overrides[get_alert_source] = lambda: KibanaAlertSource(fake, lambda: OK)
    return fake
def install_rule(world, tenant: str = "a", spec_id: str = "cpu-high"):
    """Create the registration and the Kibana rule; return the connector headers and the action body Kibana sends."""
    reg, key = register(world, world.backend, tenant)
    kibana = _Kibana()
    repo = world.repo
    backend = ElasticsearchBackend(_Es(), kibana, lambda c: repo.for_tenant(c).platform_resources)
    ref = signal_token_ref(world.tenant_ids[tenant], {})
    world.backend.add(ref.name)  # the separate signal token, not the registration (HMAC) secret
    spec = AlertRuleSpec(id=spec_id, name="CPU saturation", metric="cpu", threshold=90, severity="high")
    backend.ensure_incident_rule(admin_ctx(world, tenant), spec, "https://dpe.example.com", reg, ref,
                                 SecretResolver({BACKEND: world.backend}))
    connector = next(iter(kibana.connectors.values()))
    headers = {**connector["config"]["headers"], **connector["secrets"]["secretHeaders"]}
    body = next(iter(kibana.rules.values()))["actions"][0]["params"]["body"].encode()
    return headers, body
def signal(world, headers, body):
    return world.client.post("/v1/hooks/kibana/alerts", content=body, headers=headers)
def incidents(world, tenant: str):
    return world.repo.for_tenant(admin_ctx(world, tenant)).incidents.list()
def audit(world, tenant: str, action: str):
    return [e for e in world.repo.for_tenant(admin_ctx(world, tenant)).audit.list() if e.action == action]
def test_two_alerts_on_one_rule_make_two_incidents_and_a_replay_adds_nothing(world, es) -> None:
    headers, body = install_rule(world)
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1"), alert_doc(world, "a", "cpu-high", "u-2")]
    resp = signal(world, headers, body)
    assert resp.status_code == 202 and resp.json() == {"status": "ok", "opened": 2, "recovered": 0}
    found = incidents(world, "a")
    assert sorted(i.source_ref for i in found) == ["kibana:u-1", "kibana:u-2"]
    assert all(i.severity == "high" and i.title == "CPU saturation" and i.resource_id == "res-1" for i in found)
    for _ in range(3):
        assert signal(world, headers, body).json()["opened"] == 0
    assert len(incidents(world, "a")) == 2 and incidents(world, "b") == []
def test_signal_content_is_never_trusted(world, es) -> None:
    headers, _ = install_rule(world)
    tid = world.tenant_ids["a"]
    forged = json.dumps({"rule_id": f"{tid}-cpu-high", "incident_id": "x", "title": "INJECTED", "severity": "critical",
                         "tenant_id": world.tenant_ids["b"]}).encode()
    assert signal(world, headers, forged).json() == {"status": "ok", "opened": 0, "recovered": 0}
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1", severity="low")]
    assert signal(world, headers, forged).json()["opened"] == 1
    (only,) = incidents(world, "a")
    assert only.title == "CPU saturation" and only.severity == "low" and only.source_ref == "kibana:u-1"
def test_bad_or_missing_token_is_401_audited_and_pulls_nothing(world, es) -> None:
    headers, body = install_rule(world)
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1")]
    wrong = signal(world, {**headers, "X-DPE-Token": "not-the-token"}, body)
    missing = signal(world, {k: v for k, v in headers.items() if k != "X-DPE-Token"}, body)
    unknown = signal(world, {**headers, "X-DPE-Registration": "00000000-0000-4000-8000-0000000000ff"}, body)
    assert wrong.status_code == missing.status_code == unknown.status_code == 401
    assert wrong.json() == missing.json() == unknown.json()
    assert es.calls == [] and incidents(world, "a") == []
    events = audit(world, "a", "security.webhook_signature_invalid")
    assert len(events) == 1 and events[0].metadata == {}
def test_registration_hmac_secret_is_not_accepted_as_the_signal_token(world, es) -> None:
    headers, body = install_rule(world)
    registration_secret = world.backend.values[f"dpe/tenants/{world.tenant_ids['a']}/dataobs-hook"]
    token = headers["X-DPE-Token"]
    assert registration_secret != token
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1")]
    assert signal(world, {**headers, "X-DPE-Token": registration_secret}, body).status_code == 401
    assert es.calls == [] and incidents(world, "a") == []
    assert len(audit(world, "a", "security.webhook_signature_invalid")) == 1
    assert signal(world, headers, body).status_code == 202


def test_signal_token_ref_settings() -> None:
    ref = signal_token_ref("tenant-1", {})
    assert (ref.backend, ref.name, ref.scope) == ("aws-secretsmanager", "dpe/tenants/tenant-1/kibana-signal-token",
                                                  "tenant-1")
    with pytest.raises(ValueError):  # env backend only in dev mode
        signal_token_ref("tenant-1", {"DPE_KIBANA_SIGNAL_SECRET_BACKEND": "env"})
    dev = signal_token_ref("tenant-1", {"DPE_KIBANA_SIGNAL_SECRET_BACKEND": "env", "DPE_DEV_MODE": "true",
                                        "DPE_KIBANA_SIGNAL_SECRET_TEMPLATE": "SIGNAL_{tenant_id}"})
    assert dev.name == "SIGNAL_tenant-1"
    with pytest.raises(ValueError):  # a name outside the tenant namespace
        signal_token_ref("tenant-1", {"DPE_KIBANA_SIGNAL_SECRET_TEMPLATE": "dpe/tenants/other/{tenant_id}"})
    with pytest.raises(ValueError):
        signal_token_ref("tenant-1", {"DPE_KIBANA_SIGNAL_SECRET_TEMPLATE": "no-placeholder"})


def test_other_tenants_registration_or_rule_cannot_be_used(world, es) -> None:
    headers, body = install_rule(world, "a")
    headers_b, _ = install_rule(world, "b")
    # Tenant a's token with tenant b's registration is a bad token for b.
    assert signal(world, {**headers, "X-DPE-Registration": headers_b["X-DPE-Registration"]}, body).status_code == 401
    # Tenant b's valid signal naming tenant a's rule is refused before any pull.
    resp = signal(world, headers_b, body)
    assert resp.status_code == 422 and es.calls == []
def test_documents_outside_the_tenant_are_dropped_and_every_query_is_scoped(world, es) -> None:
    headers, body = install_rule(world, "a")
    tid_a, tid_b = world.tenant_ids["a"], world.tenant_ids["b"]
    leaked = alert_doc(world, "b", "cpu-high", "u-b")
    wrong_rule_in_space = alert_doc(world, "a", "cpu-high", "u-x")
    wrong_rule_in_space["kibana"]["alert"]["rule"]["uuid"] = f"{tid_b}-cpu-high"
    es.docs = [leaked, wrong_rule_in_space, alert_doc(world, "a", "cpu-high", "u-a")]
    assert signal(world, headers, body).json()["opened"] == 1
    assert [i.source_ref for i in incidents(world, "a")] == ["kibana:u-a"] and incidents(world, "b") == []
    (call,) = es.calls
    filters = call["body"]["query"]["bool"]["filter"]
    assert {"term": {"kibana.space_ids": f"dpe-{tid_a}"}} in filters
    assert {"term": {"kibana.alert.rule.tags": tid_a}} in filters
    assert {"term": {"kibana.alert.rule.uuid": f"{tid_a}-cpu-high"}} in filters
    assert tid_b not in json.dumps(call)
def test_alert_search_rejects_rule_ids_of_other_tenants(world) -> None:
    ctx_a = admin_ctx(world, "a")
    with pytest.raises(ValueError):
        build_alert_search(ctx_a, f"{world.tenant_ids['b']}-cpu-high", datetime.now(timezone.utc))
    with pytest.raises(ValueError):
        build_alert_search(ctx_a, "cpu-high", datetime.now(timezone.utc))
def test_recovered_alert_marks_the_incident_once(world, es) -> None:
    headers, body = install_rule(world)
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1")]
    signal(world, headers, body)
    es.docs = [alert_doc(world, "a", "cpu-high", "u-1", status="recovered")]
    assert signal(world, headers, body).json()["recovered"] == 1
    assert signal(world, headers, body).json()["recovered"] == 0
    (incident,) = incidents(world, "a")
    events = audit(world, "a", "incident.alert_recovered")
    assert len(events) == 1 and events[0].resource_id == incident.id
def test_degraded_source_accepts_the_signal_and_creates_nothing(world) -> None:
    world.client.app.dependency_overrides[get_alert_source] = lambda: DegradedAlertSource()
    headers, body = install_rule(world)
    resp = signal(world, headers, body)
    assert resp.status_code == 202 and resp.json()["status"] == "degraded" and incidents(world, "a") == []
def test_valid_signals_are_rate_limited_per_registration(world, es, monkeypatch) -> None:
    monkeypatch.setattr(alert_signal, "MAX_SIGNALS_PER_WINDOW", 2)
    headers, body = install_rule(world)
    assert [signal(world, headers, body).status_code for _ in range(3)] == [202, 202, 429]
    assert len(es.calls) == 2
def test_catch_up_poll_finds_an_alert_without_a_webhook(world, monkeypatch) -> None:
    fake = FakeAlertsEs()
    fake.docs = [alert_doc(world, "a", "cpu-high", "u-1")]
    tasks = build_scheduled_tasks(world.repo, SecretResolver({}), alert_source=KibanaAlertSource(fake, lambda: OK))
    result = tasks.tick()
    assert result.tenants[world.tenant_ids["a"]].alerts_opened == 1
    assert [i.source_ref for i in incidents(world, "a")] == ["kibana:u-1"] and incidents(world, "b") == []
    spaces = {f["term"]["kibana.space_ids"] for c in fake.calls for f in c["body"]["query"]["bool"]["filter"]
              if "kibana.space_ids" in f.get("term", {})}
    assert spaces == {f"dpe-{t}" for t in world.tenant_ids.values()}
    assert all(len([f for f in c["body"]["query"]["bool"]["filter"] if "kibana.space_ids" in f.get("term", {})]) == 1
               for c in fake.calls)
    # The next tick inside the poll interval does not pull again; a later poll adds no duplicate.
    calls = len(fake.calls)
    tasks.tick()
    assert len(fake.calls) == calls
    tasks._next_alert_poll = None
    tasks.tick()
    assert len(incidents(world, "a")) == 1
def test_alert_poll_interval_setting() -> None:
    assert alert_poll_interval({}).total_seconds() == 300
    assert alert_poll_interval({"DPE_ALERT_POLL_SECONDS": "60"}).total_seconds() == 60
    assert alert_poll_interval({"DPE_ALERT_POLL_SECONDS": "1"}).total_seconds() == 30
    with pytest.raises(ValueError):
        alert_poll_interval({"DPE_ALERT_POLL_SECONDS": "soon"})
