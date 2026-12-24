"""License detection and the license-aware status document, against a fake Elasticsearch."""
from __future__ import annotations
import json
import pytest
from dpe_obs import es_http, license_cli
from dpe_obs.backend import status_document
from dpe_obs.es_http import HttpElasticsearch, environment_license_status
from dpe_obs.license import LicenseStatus, parse_license
from dpe_obs.version import evaluate_versions
from test_es_http import ENV, FakeOpener, FakeResponse
OK = evaluate_versions("9.6.1", "9.6.1")
TRIAL_EXPIRY_MS = 1893456000000  # 2030-01-01T00:00:00Z
def doc(type_: str, status: str = "active", expiry: int | None = TRIAL_EXPIRY_MS) -> dict:
    body = {"status": status, "type": type_, "uid": "x"}
    if expiry is not None:
        body["expiry_date_in_millis"] = expiry
    return {"license": body}
class FakeEs:
    """``GET /_license`` answers with ``license``; the status route reads it through ``HttpElasticsearch``."""
    def __init__(self, license_doc: object) -> None:
        self.license_doc = license_doc
    def license(self) -> dict:
        if isinstance(self.license_doc, Exception):
            raise self.license_doc
        return self.license_doc
def read(fake: FakeEs) -> LicenseStatus | None:
    try:
        parsed = parse_license(fake.license())
    except Exception:  # noqa: BLE001 - mirrors environment_license_status
        return None
    return None if parsed.type == "unknown" and parsed.status == "unknown" else parsed
def test_active_trial_enables_everything_on_96():
    status = read(FakeEs(doc("trial")))
    assert status == LicenseStatus(type="trial", status="active", expires_at="2030-01-01T00:00:00Z")
    body = status_document("elasticsearch", OK, status, "bundled")
    assert body["pilot_only"] is True and body["mode"] == "bundled"
    assert body["license"] == {"type": "trial", "status": "active", "expires_at": "2030-01-01T00:00:00Z"}
    assert all(body["capabilities"][k] for k in ("slo", "alerting", "anomaly"))
    assert body["capability_reasons"] == {} and body["reason"] is None
def test_basic_license_has_no_expiry_and_disables_the_three_features():
    status = read(FakeEs(doc("basic", expiry=None)))
    assert status == LicenseStatus(type="basic", status="active", expires_at=None)
    body = status_document("elasticsearch", OK, status)
    assert [body["capabilities"][k] for k in ("slo", "alerting", "anomaly")] == [False] * 3
    assert body["capability_reasons"] == {k: "license_basic" for k in ("slo", "alerting", "anomaly")}
    assert body["reason"] == "license_basic" and body["pilot_only"] is False
def test_expired_trial_disables_the_three_features():
    status = read(FakeEs(doc("trial", "expired")))
    body = status_document("elasticsearch", OK, status, "bundled")
    assert status.status == "expired" and status.expires_at == "2030-01-01T00:00:00Z"
    assert set(body["capability_reasons"].values()) == {"license_expired"}
    assert not any(body["capabilities"][k] for k in ("slo", "alerting", "anomaly"))
def test_platinum_active_enables_and_gold_does_not():
    plat = status_document("elasticsearch", OK, read(FakeEs(doc("platinum"))))
    assert all(plat["capabilities"][k] for k in ("slo", "alerting", "anomaly"))
    gold = status_document("elasticsearch", OK, read(FakeEs(doc("gold"))))
    assert set(gold["capability_reasons"].values()) == {"license_basic"}
@pytest.mark.parametrize("payload", [RuntimeError("down"), {}, {"license": "x"}, None, {"license": {"type": 5}}])
def test_unreadable_license_gives_null_license_and_license_unknown(payload):
    assert parse_license(payload if not isinstance(payload, Exception) else None) == LicenseStatus()
    body = status_document("elasticsearch", OK, read(FakeEs(payload)))
    assert body["license"] is None and body["reason"] == "license_unknown"
    assert [body["capabilities"][k] for k in ("slo", "alerting", "anomaly")] == [False] * 3
    assert set(body["capability_reasons"].values()) == {"license_unknown"}
def test_version_below_96_wins_over_license_and_keeps_expiry():
    status = read(FakeEs(doc("trial")))
    body = status_document("elasticsearch", evaluate_versions("9.5.2", "9.5.2"), status)
    assert not any(body["capabilities"].values())
    assert set(body["capability_reasons"].values()) == {"version_unsupported"}
    assert body["license"]["expires_at"] == "2030-01-01T00:00:00Z"
def test_status_document_rejects_unknown_mode():
    with pytest.raises(ValueError):
        status_document("elasticsearch", OK, None, "sideways")
def test_http_license_probe_reads_get_license_and_is_unknown_when_unreachable(monkeypatch):
    opener = FakeOpener({("GET", "/_license"): FakeResponse(200, doc("trial"))})
    monkeypatch.setattr(es_http, "_OPENER", opener)
    assert environment_license_status(ENV).type == "trial"
    assert opener.calls[0][0] == ("GET", "/_license")
    monkeypatch.setattr(es_http, "_OPENER", FakeOpener({("GET", "/_license"): 500}))
    assert environment_license_status(ENV) is None
    assert environment_license_status({}) is None
def test_license_cached_for_the_ttl(monkeypatch):
    opener = FakeOpener({("GET", "/_license"): FakeResponse(200, doc("basic", expiry=None))})
    monkeypatch.setattr(es_http, "_OPENER", opener)
    now = [0.0]
    probe = es_http.cached_license_status(ENV, ttl=30, clock=lambda: now[0])
    probe(), probe()
    assert len(opener.calls) == 1
    now[0] = 31
    probe()
    assert len(opener.calls) == 2
def test_http_license_methods_use_fixed_paths(monkeypatch):
    opener = FakeOpener({("GET", "/_license/trial_status"): FakeResponse(200, {"eligible_to_start_trial": True}),
                         ("POST", "/_license/start_trial?acknowledge=true"):
                             FakeResponse(200, {"acknowledged": True, "trial_was_started": True})})
    monkeypatch.setattr(es_http, "_OPENER", opener)
    es = HttpElasticsearch("https://es.example.invalid:9200", ENV)
    assert es.trial_status() == {"eligible_to_start_trial": True}
    assert es.start_trial()["trial_was_started"] is True
    assert [c[0] for c in opener.calls] == [("GET", "/_license/trial_status"),
                                           ("POST", "/_license/start_trial?acknowledge=true")]
class CliEs:
    def __init__(self, eligible: bool = True, started: bool = True) -> None:
        self.calls, self.eligible, self.started = [], eligible, started
        self.current = doc("basic", expiry=None)
    def trial_status(self):
        return {"eligible_to_start_trial": self.eligible}
    def start_trial(self):
        self.calls.append("start")
        if self.started:
            self.current = doc("trial")
        return {"trial_was_started": self.started}
    def license(self):
        return self.current
def test_cli_status_prints_type_and_expiry_and_never_a_key(capsys):
    assert license_cli.main(["status"], ENV, CliEs()) == 0
    out = capsys.readouterr().out
    assert out.strip() == "license type=basic status=active expires_at=never" and "key-value" not in out
def test_cli_start_trial_needs_acknowledge_and_reports_the_new_license(capsys):
    es = CliEs()
    assert license_cli.main(["start-trial"], ENV, es) == 2 and es.calls == []
    assert license_cli.main(["start-trial", "--acknowledge"], ENV, es) == 0
    assert "type=trial status=active expires_at=2030-01-01T00:00:00Z" in capsys.readouterr().out
def test_cli_start_trial_refuses_when_not_eligible(capsys):
    es = CliEs(eligible=False)
    assert license_cli.main(["start-trial", "--acknowledge"], ENV, es) == 1 and es.calls == []
    assert "cannot be started" in capsys.readouterr().err
def test_cli_requires_an_https_url(capsys):
    assert license_cli.main(["status"], {"DPE_ELASTICSEARCH_URL": "http://es:9200"}) == 2
