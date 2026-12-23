from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from dpe.secrets import SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_obs import ElasticsearchGateway, compute_dora, delivery_event_from_run, evaluate_versions, security_gate
from dpe_obs.delivery import DeliveryEvent, DeliveryWebhookIngestor, FindingImportError, detect_format
from dpe_obs.delivery.importers import MAX_BODY_BYTES, import_findings
from dpe_obs.delivery.normalizers import NORMALIZERS, NormalizeError
from dpe_obs.delivery.webhook import sign_body
from dpe_obs.models import FieldFilter, Query, TimeRange
from dpe_obs.query import write_index
from dpe_store.models import DeploymentRun, SecretRef

NOW = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
TENANT_A = "aaaaaaaa-0000-4000-8000-000000000001"
TENANT_B = "bbbbbbbb-0000-4000-8000-000000000002"
KEY = "unit-test-signing-key"
RANGE = TimeRange(start=NOW - timedelta(days=10), end=NOW)


def ctx(tenant: str = TENANT_A, role: Role = Role.builder, status: TenantStatus = TenantStatus.active):
    return TenantContext(tenant_id=tenant, user_id="u1", role=role, tenant_status=status)


class FakeIndexer:
    def __init__(self):
        self.items: list[tuple[str, dict[str, Any], str]] = []

    def index(self, index, document, doc_id):
        self.items.append((index, document, doc_id))


class RecordingAudit:
    def __init__(self):
        self.events: list[tuple[str, str, str, dict[str, Any]]] = []

    def append(self, action, resource_type, resource_id, metadata):
        self.events.append((action, resource_type, resource_id, metadata))


class FakeBackend:
    def __init__(self, value: str = KEY):
        self.value = value

    def fetch(self, name: str) -> str:
        return self.value


def build(ref_scope: str | None = TENANT_A, backends=None):
    indexer, audit = FakeIndexer(), RecordingAudit()
    ref = SecretRef(backend="aws-secretsmanager", name="hooks/delivery", scope=ref_scope) if ref_scope else None
    resolver = SecretResolver(backends if backends is not None else {"aws-secretsmanager": FakeBackend()})
    ingestor = DeliveryWebhookIngestor(resolver, indexer, lambda c: audit, lambda c: ref, clock=lambda: NOW)
    return ingestor, indexer, audit


def post(ingestor, source, payload, context=None, key=KEY, headers=None):
    body = json.dumps(payload).encode()
    sent = {"X-DPE-Signature": sign_body(key, body)}
    sent.update(headers or {})
    return ingestor.handle(context or ctx(), source, body, sent), body


GITHUB_RUN = {
    "workflow_run": {"id": 77, "name": "deploy", "head_branch": "main", "head_sha": "abc123", "status": "completed",
                     "conclusion": "failure", "run_started_at": "2025-03-10T10:00:00Z",
                     "updated_at": "2025-03-10T10:05:00Z", "head_commit": {"timestamp": "2025-03-10T09:00:00Z"}},
    "repository": {"full_name": "acme/orders"},
}
GITHUB_DEPLOY = {
    "deployment": {"id": 9, "sha": "def456", "ref": "main", "environment": "production",
                   "created_at": "2025-03-10T10:00:00Z"},
    "deployment_status": {"state": "success", "created_at": "2025-03-10T10:02:00Z", "environment": "production"},
    "repository": {"full_name": "acme/orders"},
}
GITLAB = {
    "object_kind": "pipeline",
    "object_attributes": {"id": 5, "ref": "main", "sha": "s1", "status": "failed",
                          "created_at": "2025-03-10 10:00:00 UTC", "finished_at": "2025-03-10 10:03:00 UTC",
                          "duration": 180},
    "project": {"path_with_namespace": "acme/orders"}, "commit": {"timestamp": "2025-03-10T09:30:00Z"},
    "builds": [{"name": "unit-tests", "status": "failed", "failure_reason": "script_failure"},
               {"name": "build", "status": "success"}],
}
JENKINS = {"name": "orders-ci", "build": {"number": 12, "phase": "COMPLETED", "status": "SUCCESS",
                                          "timestamp": 1741600800000, "duration": 90000,
                                          "scm": {"branch": "origin/main", "commit": "c0ffee"}},
           "environment": "prod"}
AZURE = {"eventType": "build.complete",
         "resource": {"id": 31, "result": "succeeded", "sourceBranch": "refs/heads/main", "sourceVersion": "fe12",
                      "startTime": "2025-03-10T10:00:00Z", "finishTime": "2025-03-10T10:04:00Z",
                      "definition": {"name": "orders"}, "repository": {"name": "orders"}}}


# --- normalizers -----------------------------------------------------------------------------------------------

def test_github_workflow_run_failure():
    (event,) = NORMALIZERS["github"](GITHUB_RUN, {})
    assert (event.source, event.kind, event.status, event.project_id) == ("github", "pipeline", "failed", "acme/orders")
    assert event.duration_seconds == 300 and event.commit == "abc123" and event.branch == "main"
    assert event.commit_time == datetime(2025, 3, 10, 9, 0, tzinfo=timezone.utc)


def test_github_deployment_status_marks_production():
    (event,) = NORMALIZERS["github"](GITHUB_DEPLOY, {})
    assert event.kind == "deployment" and event.status == "succeeded"
    assert event.environment_id == "production" and event.environment_type == "production"


def test_gitlab_pipeline_reports_failing_step():
    (event,) = NORMALIZERS["gitlab"](GITLAB, {})
    assert event.status == "failed" and event.failure_step == "unit-tests" and event.error == "script_failure"
    assert event.duration_seconds == 180 and event.finished_at == datetime(2025, 3, 10, 10, 3, tzinfo=timezone.utc)


def test_jenkins_notification_with_environment():
    (event,) = NORMALIZERS["jenkins"](JENKINS, {})
    assert event.status == "succeeded" and event.kind == "deployment" and event.environment_type == "production"
    assert event.duration_seconds == 90 and event.finished_at == event.started_at + timedelta(seconds=90)


def test_azure_devops_build_complete():
    (event,) = NORMALIZERS["azuredevops"](AZURE, {})
    assert event.status == "succeeded" and event.project_id == "orders" and event.duration_seconds == 240


@pytest.mark.parametrize("source", sorted(NORMALIZERS))
def test_normalizers_reject_unrelated_payloads(source):
    with pytest.raises(NormalizeError):
        NORMALIZERS[source]({"hello": "world"}, {})


def test_failure_error_text_is_redacted():
    payload = json.loads(json.dumps(GITLAB))
    payload["builds"][0]["failure_reason"] = "login failed password=hunter2"
    (event,) = NORMALIZERS["gitlab"](payload, {})
    assert "hunter2" not in (event.error or "")


# --- importers -------------------------------------------------------------------------------------------------

SARIF = {"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "runs": [{
    "tool": {"driver": {"name": "semgrep"}},
    "results": [{"ruleId": "py.sql-injection", "level": "error", "message": {"text": "SQL built from input"},
                 "locations": [{"physicalLocation": {"artifactLocation": {"uri": "app/db.py"},
                                                     "region": {"startLine": 12}}}]},
                {"ruleId": "py.todo", "level": "note", "message": {"text": "note"}}]}]}
CYCLONEDX = {"bomFormat": "CycloneDX", "components": [{"name": "a"}, {"name": "b"}], "vulnerabilities": [
    {"id": "CVE-2024-1", "ratings": [{"severity": "critical"}], "description": "bad", "affects": [{"ref": "pkg:a"}]}]}
SPDX = {"spdxVersion": "SPDX-2.3", "packages": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}
TRIVY = {"ArtifactName": "orders:1.0", "Results": [{"Target": "orders:1.0 (debian)", "Vulnerabilities": [
    {"VulnerabilityID": "CVE-2024-2", "PkgName": "openssl", "InstalledVersion": "1.1", "Severity": "HIGH",
     "Title": "openssl flaw"}], "Misconfigurations": [{"ID": "DS002", "Severity": "MEDIUM", "Title": "root user"}]}]}
RAW_SECRET = "AKIAIOSFODNN7EXAMPLE-very-secret"
GITLEAKS = [{"RuleID": "aws-access-token", "Description": "AWS access key", "File": "config/dev.env",
             "StartLine": 4, "Secret": RAW_SECRET, "Match": f"key={RAW_SECRET}", "Fingerprint": f"c:{RAW_SECRET}"}]


def imported(document, **kwargs):
    return import_findings(document, project_id="orders", observed_at=NOW, **kwargs)


def test_detect_format_for_each_report():
    assert [detect_format(d) for d in (SARIF, CYCLONEDX, SPDX, TRIVY, GITLEAKS, {"x": 1}, [])] == \
        ["sarif", "cyclonedx", "spdx", "trivy", "gitleaks", None, None]


def test_sarif_import():
    result = imported(SARIF)
    assert [(f.rule_id, f.severity, f.kind) for f in result.findings] == \
        [("py.sql-injection", "high", "sast"), ("py.todo", "low", "sast")]
    assert result.findings[0].location == "app/db.py:12"


def test_cyclonedx_import_reports_components_and_vulnerabilities():
    result = imported(CYCLONEDX)
    assert result.components == 2 and [(f.rule_id, f.severity) for f in result.findings] == [("CVE-2024-1", "critical")]


def test_spdx_import_has_components_and_no_findings():
    result = imported(json.dumps(SPDX))
    assert result.format == "spdx" and result.components == 3 and result.findings == []


def test_trivy_import_maps_vulnerabilities_and_misconfigurations():
    result = imported(TRIVY)
    assert [(f.kind, f.rule_id, f.severity) for f in result.findings] == \
        [("container", "CVE-2024-2", "high"), ("iac", "DS002", "medium")]


def test_gitleaks_import_drops_secret_values():
    result = imported(GITLEAKS)
    (finding,) = result.findings
    assert finding.kind == "secret" and finding.location == "config/dev.env:4" and finding.severity == "high"
    assert RAW_SECRET not in repr(finding.model_dump()) and RAW_SECRET not in repr(finding.to_document(ctx()))


@pytest.mark.parametrize("raw", [b"not json", b"[1, 2]", b'{"unknown": true}', b'"text"'])
def test_import_rejects_malformed_or_unknown_reports(raw):
    with pytest.raises(FindingImportError):
        imported(raw)


def test_import_rejects_oversized_report():
    with pytest.raises(FindingImportError):
        imported(b" " * (MAX_BODY_BYTES + 1))


def test_security_gate_threshold():
    findings = imported(SARIF).findings
    assert security_gate(findings, "high").status == "fail"
    assert security_gate(findings, "critical").status == "pass"
    assert security_gate([], "low").status == "pass"


# --- DORA ------------------------------------------------------------------------------------------------------

def deploy(status="succeeded", hours_ago=5, commit_hours=None, kind="deployment", env="production"):
    finished = NOW - timedelta(hours=hours_ago)
    return DeliveryEvent(
        source="github", kind=kind, run_id=f"{status}-{hours_ago}-{kind}-{env}", project_id="orders",
        environment_id=env, environment_type="production" if env == "production" else "other", status=status,
        started_at=finished - timedelta(minutes=5), finished_at=finished,
        commit_time=finished - timedelta(hours=commit_hours) if commit_hours is not None else None)


def test_dora_without_events_is_no_data_not_zero():
    result = compute_dora([], RANGE)
    assert result.status == "no_data"
    assert result.deployment_frequency_per_day is None and result.change_failure_rate is None


def test_dora_zero_length_range_is_no_data():
    point = TimeRange(start=NOW, end=NOW)
    assert compute_dora([deploy()], point).status == "no_data"


def test_dora_events_outside_range_are_no_data():
    assert compute_dora([deploy(hours_ago=24 * 30)], RANGE).status == "no_data"


def test_dora_values():
    events = [deploy("succeeded", 5, commit_hours=2), deploy("succeeded", 30, commit_hours=4), deploy("failed", 50)]
    incidents = [(NOW - timedelta(hours=9), NOW - timedelta(hours=8)), (NOW - timedelta(hours=3), None)]
    result = compute_dora(events, RANGE, incidents)
    assert result.status == "ok"
    assert result.deployment_frequency_per_day == pytest.approx(2 / 10)
    assert result.change_failure_rate == pytest.approx(1 / 3)
    assert result.lead_time_seconds_median == pytest.approx(3 * 3600)
    assert result.time_to_restore_seconds_median == pytest.approx(3600)


def test_dora_metrics_without_inputs_are_none_when_events_exist():
    result = compute_dora([deploy(kind="pipeline")], RANGE)
    assert result.status == "ok"
    assert result.deployment_frequency_per_day is None and result.change_failure_rate is None
    assert result.lead_time_seconds_median is None and result.time_to_restore_seconds_median is None


def test_dora_ignores_non_production_deployments():
    result = compute_dora([deploy(env="staging"), deploy("failed", 6)], RANGE)
    assert result.change_failure_rate == 1.0 and result.deployment_frequency_per_day == 0.0


def test_delivery_event_from_deployment_run():
    run = DeploymentRun(
        id="r1", created_at=NOW - timedelta(minutes=10), tenant_id=TENANT_A, project_id="p1", environment_id="e1",
        blueprint_id="b1", blueprint_version=1, action="apply", status="failed", requested_by="u1",
        error="boom token=abc123", updated_at=NOW)
    event = delivery_event_from_run(run, "res-1", environment_type="production")
    assert (event.kind, event.status, event.resource_id) == ("deployment", "failed", "res-1")
    assert event.duration_seconds == 600
    assert "abc123" not in (event.error or "")


# --- gateway reads ---------------------------------------------------------------------------------------------

class FakeES:
    def __init__(self, hits):
        self.hits, self.calls = hits, []

    def search(self, *, index, body, request_timeout):
        self.calls.append({"index": index, "body": body})
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}


def gateway(client):
    return ElasticsearchGateway(client, lambda: evaluate_versions("9.6.0", "9.6.1"), clock=lambda: NOW)


def test_gateway_delivery_events_is_tenant_scoped_and_drops_foreign_documents():
    own = deploy().to_document(ctx(TENANT_A))
    foreign = deploy(hours_ago=6).to_document(ctx(TENANT_B))
    client = FakeES([own, foreign, {"dpe.tenant": TENANT_A, "broken": True}])
    query = Query(filters=[FieldFilter(field="dpe.project", values=["orders"])])
    result = gateway(client).delivery_events(ctx(TENANT_A), query)
    assert result.observability_status == "ok"
    assert [e.run_id for e in result.data] == [deploy().run_id]
    call = client.calls[0]
    assert call["index"] == f"dataobs-{TENANT_A}-delivery-*"
    assert call["body"]["query"]["bool"]["filter"] == [{"term": {"dpe.tenant": TENANT_A}}]


def test_gateway_security_findings_cross_tenant_returns_nothing():
    foreign_docs = [f.to_document(ctx(TENANT_B)) for f in imported(SARIF).findings]
    result = gateway(FakeES(foreign_docs)).security_findings(ctx(TENANT_A), Query())
    assert result.data == []


def test_gateway_slo_counts_sums_tenant_documents():
    docs = [{"dpe.tenant": TENANT_A, "slo.id": "s1", "slo.good": 90, "slo.total": 100},
            {"dpe.tenant": TENANT_A, "slo.id": "s1", "slo.good": 5, "slo.total": 4},
            {"dpe.tenant": TENANT_B, "slo.id": "s1", "slo.good": 1, "slo.total": 1},
            {"dpe.tenant": TENANT_A, "slo.id": "s1", "slo.good": 9, "slo.total": 10}]
    client = FakeES(docs)
    result = gateway(client).slo_counts(ctx(TENANT_A), "s1", RANGE)
    assert (result.data.good, result.data.total) == (99, 110)
    assert client.calls[0]["index"] == f"dataobs-{TENANT_A}-slo-*"


def test_slo_counts_unsupported_version_returns_status():
    gw = ElasticsearchGateway(FakeES([]), lambda: evaluate_versions("9.5.0", "9.5.0"), clock=lambda: NOW)
    result = gw.slo_counts(ctx(), "s1", RANGE)
    assert result.data is None and result.observability_status == "unsupported_version"


def test_write_index_is_monthly_tenant_bound_and_kind_checked():
    assert write_index(ctx(), "delivery", NOW) == f"dataobs-{TENANT_A}-delivery-2025.03"
    with pytest.raises(ValueError):
        write_index(ctx(), "logs", NOW)
    with pytest.raises(ValueError):
        write_index(ctx("Bad Tenant"), "delivery", NOW)


# --- webhook ingestion -----------------------------------------------------------------------------------------

def test_valid_webhook_is_accepted_and_indexed_with_context_tenant():
    ingestor, indexer, audit = build()
    outcome, _ = post(ingestor, "github", GITHUB_RUN)
    assert (outcome.status_code, outcome.accepted, outcome.indexed) == (202, True, 1)
    (index, document, doc_id), = indexer.items
    assert index == f"dataobs-{TENANT_A}-delivery-2025.03"
    assert document["dpe.tenant"] == TENANT_A and document["delivery.status"] == "failed"
    assert audit.events == []


def test_body_tenant_id_is_ignored_for_scope():
    ingestor, indexer, _ = build()
    payload = {**GITHUB_RUN, "tenant_id": TENANT_B, "dpe.tenant": TENANT_B}
    outcome, _ = post(ingestor, "github", payload)
    assert outcome.status_code == 202
    assert all(doc["dpe.tenant"] == TENANT_A and TENANT_B not in index for index, doc, _ in indexer.items)


def test_redelivery_uses_the_same_document_id():
    ingestor, indexer, _ = build()
    post(ingestor, "github", GITHUB_RUN)
    post(ingestor, "github", GITHUB_RUN)
    assert indexer.items[0][2] == indexer.items[1][2]


def test_project_and_environment_headers_override_payload():
    ingestor, indexer, _ = build()
    post(ingestor, "gitlab", GITLAB, headers={"X-DPE-Project": "orders-api", "X-DPE-Environment": "live"})
    document = indexer.items[0][1]
    assert document["dpe.project"] == "orders-api" and document["dpe.environment"] == "live"
    assert document["dpe.environment_type"] == "production"


def test_github_signature_header_is_accepted():
    ingestor, indexer, _ = build()
    body = json.dumps(GITHUB_RUN).encode()
    outcome = ingestor.handle(ctx(), "github", body, {"X-Hub-Signature-256": sign_body(KEY, body)})
    assert outcome.status_code == 202 and len(indexer.items) == 1


def test_invalid_signature_returns_401_indexes_nothing_and_audits_without_secrets():
    ingestor, indexer, audit = build()
    body = json.dumps(GITHUB_RUN).encode()
    bad = sign_body("wrong-key", body)
    outcome = ingestor.handle(ctx(), "github", body, {"X-DPE-Signature": bad})
    assert (outcome.status_code, outcome.accepted, outcome.reason) == (401, False, "invalid_signature")
    assert indexer.items == []
    (action, resource_type, resource_id, metadata), = audit.events
    assert action == "security.webhook.rejected" and metadata == {"source": "github", "reason": "invalid_signature"}
    dump = repr(audit.events)
    assert bad not in dump and KEY not in dump and "acme/orders" not in dump


def test_missing_signature_header_is_rejected_and_audited():
    ingestor, indexer, audit = build()
    outcome = ingestor.handle(ctx(), "github", b"{}", {})
    assert outcome.status_code == 401 and outcome.reason == "missing_signature"
    assert indexer.items == [] and audit.events[0][0] == "security.webhook.rejected"


def test_uppercase_signature_is_rejected():
    ingestor, indexer, _ = build()
    body = json.dumps(GITHUB_RUN).encode()
    outcome = ingestor.handle(ctx(), "github", body, {"X-DPE-Signature": sign_body(KEY, body).upper()})
    assert outcome.status_code == 401 and indexer.items == []


@pytest.mark.parametrize("scope,backends,reason", [
    (None, None, "no_secret_configured"),
    (TENANT_B, None, "secret_scope_mismatch"),
    (TENANT_A, {}, "secret_unavailable"),
])
def test_unresolvable_secret_fails_closed_with_401(scope, backends, reason):
    ingestor, indexer, audit = build(ref_scope=scope, backends=backends)
    outcome, _ = post(ingestor, "github", GITHUB_RUN)
    assert (outcome.status_code, outcome.reason) == (401, reason)
    assert indexer.items == []
    assert audit.events[0][3] == {"source": "github", "reason": reason}


def test_unknown_source_is_404_without_audit():
    ingestor, indexer, audit = build()
    outcome, _ = post(ingestor, "bitbucket", GITHUB_RUN)
    assert outcome.status_code == 404 and indexer.items == [] and audit.events == []


def test_unparseable_body_with_valid_signature_is_422():
    ingestor, indexer, audit = build()
    outcome, _ = post(ingestor, "github", {"nothing": "useful"})
    assert (outcome.status_code, outcome.reason) == (422, "unprocessable_payload")
    assert indexer.items == [] and audit.events == []
    body = b"not json"
    assert ingestor.handle(ctx(), "github", body, {"X-DPE-Signature": sign_body(KEY, body)}).status_code == 422


def test_suspended_tenant_cannot_write_through_webhook():
    ingestor, indexer, _ = build()
    outcome, _ = post(ingestor, "github", GITHUB_RUN, context=ctx(status=TenantStatus.suspended))
    assert outcome.status_code == 403 and outcome.reason == "tenant_suspended" and indexer.items == []


# --- findings import through the ingestor ----------------------------------------------------------------------

def test_import_findings_indexes_without_the_raw_secret_and_audits_counts():
    ingestor, indexer, audit = build()
    outcome = ingestor.import_findings(ctx(), GITLEAKS, "orders", environment_id="dev")
    assert (outcome.format, outcome.imported) == ("gitleaks", 1)
    index, document, _ = indexer.items[0]
    assert index == f"dataobs-{TENANT_A}-security-2025.03" and document["dpe.tenant"] == TENANT_A
    assert RAW_SECRET not in repr(indexer.items) and RAW_SECRET not in repr(audit.events)
    assert audit.events[0][0] == "security.findings.imported" and audit.events[0][3]["imported"] == 1


def test_import_findings_suspended_and_viewer_are_rejected():
    ingestor, indexer, _ = build()
    with pytest.raises(PermissionError):
        ingestor.import_findings(ctx(status=TenantStatus.suspended), SARIF, "orders")
    with pytest.raises(PermissionError):
        ingestor.import_findings(ctx(role=Role.viewer), SARIF, "orders")
    assert indexer.items == []


def test_import_findings_ignores_tenant_in_body():
    ingestor, indexer, _ = build()
    ingestor.import_findings(ctx(), {**SARIF, "tenant_id": TENANT_B}, "orders")
    assert {doc["dpe.tenant"] for _, doc, _ in indexer.items} == {TENANT_A}


def test_oversized_body_is_rejected_before_any_hmac_is_computed(monkeypatch):
    import dpe_obs.delivery.webhook as webhook_module
    ingestor, indexer, audit = build()
    computed = []
    monkeypatch.setattr(webhook_module, "verify_signature", lambda *a, **k: computed.append(a) or True)
    monkeypatch.setattr(webhook_module, "sign_body", lambda *a, **k: computed.append(a) or "")
    body = b"x" * (webhook_module.MAX_WEBHOOK_BYTES + 1)
    outcome = ingestor.handle(ctx(), "github", body, {"X-DPE-Signature": "sha256=" + "0" * 64})
    assert (outcome.status_code, outcome.accepted, outcome.reason) == (422, False, "payload_too_large")
    assert computed == [] and indexer.items == [] and audit.events == []
