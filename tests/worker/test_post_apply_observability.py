"""After a successful apply the worker registers resources and creates the default Kibana rules (fake clients)."""
from __future__ import annotations
import logging
from datetime import datetime, timezone
import pytest
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.incidents.alert_signal import pull_and_sync
from dpe_obs.alerts import KibanaAlertSource
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.monitors import load_catalog
from dpe_obs.post_apply import ObservabilityProvisioner
from dpe_obs.signal_token import signal_token_ref
from dpe_obs.version import evaluate_versions
from dpe_store.models import RunAction, SecretRef
from dpe_worker import JobResult
from worker_world import ScriptedRunner, make_world, make_worker
TOKEN_VALUE = "signal-token-for-tests-0001"
OK = JobResult(True, outputs={})
ENV = {"DPE_PUBLIC_URL": "https://dpe.example.invalid"}
class FakeTokenBackend:
    def fetch(self, name: str) -> str:
        return TOKEN_VALUE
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


class FakeAlertsEs:
    def __init__(self) -> None:
        self.docs: list[dict] = []
    def search(self, *, index, body, request_timeout):
        return {"hits": {"hits": [{"_source": d} for d in self.docs]}}
def provisioner(world, es=None, kibana=None, env=None):
    es, kibana = es or FakeEs(), kibana or FakeKibana()
    backend = ElasticsearchBackend(es, kibana, lambda c: world.repo.for_tenant(c).platform_resources)
    resolver = SecretResolver({"aws-secretsmanager": FakeTokenBackend()})
    return ObservabilityProvisioner(backend, resolver, env if env is not None else ENV), es, kibana
def register(world) -> str:
    ref = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{world.ctx.tenant_id}/dataobs-hook",
                    scope=world.ctx.tenant_id)
    return world.t.dataobs_registrations.set(ref).id
def run_apply(world, observability, action=RunAction.apply):
    worker, queue = make_worker(world, ScriptedRunner([OK]), observability=observability)
    run = world.new_run(action)
    queue.enqueue(run.id, world.ctx)
    assert worker.run_once() is True
    return run
def rules_of(kibana, world) -> set[str]:
    return {rule_id for (space, rule_id) in kibana.rules if space == f"dpe-{world.ctx.tenant_id}"}
def test_apply_creates_default_rules_then_alert_becomes_incident_and_repeat_adds_nothing():
    world = make_world()
    register(world)
    prov, es, kibana = provisioner(world)
    run_apply(world, prov)
    tid = world.ctx.tenant_id
    expected = {f"{tid}-{m['id']}" for m in load_catalog()}
    assert rules_of(kibana, world) == expected and kibana.spaces and f"dataobs-{tid}-logs" in es.templates
    # Every connector carries the separate signal token and the registration id of the tenant.
    registration = world.t.dataobs_registrations.get()
    for (_, _), connector in kibana.connectors.items():
        assert connector["secrets"]["secretHeaders"]["X-DPE-Token"] == TOKEN_VALUE
        assert connector["config"]["headers"]["X-DPE-Registration"] == registration.id
    assert signal_token_ref(tid, {}).name == f"dpe/tenants/{tid}/kibana-signal-token"
    # A firing alert on one of those rules becomes one incident through the same pull the signal route runs.
    rule_id = sorted(expected)[0]
    fake = FakeAlertsEs()
    rule = kibana.rules[(f"dpe-{tid}", rule_id)]
    fake.docs = [{"@timestamp": datetime.now(timezone.utc).isoformat(), "kibana": {
        "space_ids": [f"dpe-{tid}"], "alert": {"uuid": "u-1", "status": "active",
                                               "rule": {"uuid": rule_id, "name": rule["name"], "tags": rule["tags"]}}}}]
    source = KibanaAlertSource(fake, lambda: evaluate_versions("9.6.0", "9.6.0"))
    now = datetime.now(timezone.utc)
    assert pull_and_sync(world.ctx, world.repo, source, rule_id, Redactor(), None, None, now).opened == 1
    assert [i.source_ref for i in world.t.incidents.list()] == ["kibana:u-1"]
    # Running the apply again creates no duplicate rule, connector or resource.
    before = (dict(kibana.rules), dict(kibana.connectors), len(world.t.platform_resources.list()))
    run_apply(world, prov)
    assert (dict(kibana.rules), dict(kibana.connectors), len(world.t.platform_resources.list())) == before
    assert pull_and_sync(world.ctx, world.repo, source, rule_id, Redactor(), None, None, now).opened == 0
    assert len(world.t.incidents.list()) == 1
def test_other_tenant_is_untouched():
    world, other = make_world(), make_world()
    register(world)
    prov, _, kibana = provisioner(world)
    run_apply(world, prov)
    assert rules_of(kibana, world) and rules_of(kibana, other) == set()
    assert all(space == f"dpe-{world.ctx.tenant_id}" for (space, _) in kibana.rules)
    assert other.t.platform_resources.list() == [] and other.t.incidents.list() == []
def test_plan_runs_do_nothing():
    world = make_world()
    register(world)
    prov, es, kibana = provisioner(world)
    run_apply(world, prov, RunAction.plan)
    assert kibana.rules == {} and kibana.spaces == {} and es.templates == {}
def test_backend_failure_does_not_fail_the_run(caplog):
    world = make_world()
    register(world)
    es = FakeEs()
    es.fail = True  # the message carries a fake key value that must not reach the logs
    prov, _, kibana = provisioner(world, es=es)
    with caplog.at_level(logging.WARNING):
        run = run_apply(world, prov)
    assert world.t.runs.get(run.id).status.value == "succeeded"
    assert kibana.rules == {}
    assert "abc123" not in caplog.text
def test_missing_registration_or_public_url_skips_rules():
    world = make_world()
    prov, _, kibana = provisioner(world)
    assert run_apply(world, prov) and kibana.rules == {}  # no registration
    register(world)
    prov, _, kibana = provisioner(world, env={})
    run_apply(world, prov)
    assert kibana.rules == {}
def test_suspended_tenant_cannot_write():
    world = make_world()
    register(world)
    prov, es, kibana = provisioner(world)
    suspended = TenantContext(world.ctx.tenant_id, "worker", Role.admin, TenantStatus.suspended)
    run = world.new_run(RunAction.apply)
    assert prov.after_apply(suspended, run, world.t) is False
    assert kibana.rules == {} and kibana.spaces == {} and es.templates == {}
def test_provisioner_off_for_dataobs_backend():
    world = make_world()
    register(world)
    prov, _, kibana = provisioner(world, env={**ENV, "DPE_OBSERVABILITY_BACKEND": "dataobs"})
    run_apply(world, prov)
    assert kibana.rules == {}
def test_build_observability_is_off_without_urls_and_public_url(caplog):
    from dpe_worker.__main__ import build_observability
    world = make_world()
    assert build_observability(SecretResolver({}), world.repo, False, {}) is None
    urls = {"DPE_ELASTICSEARCH_URL": "https://es.example.invalid:9200", "DPE_KIBANA_URL": "https://kb.example.invalid"}
    assert build_observability(SecretResolver({}), world.repo, False, urls) is None  # no DPE_PUBLIC_URL
    assert build_observability(SecretResolver({}), world.repo, False, {**urls, **ENV}) is not None
    http = {**urls, "DPE_PUBLIC_URL": "http://dpe.example.invalid"}
    assert build_observability(SecretResolver({}), world.repo, False, http) is None
