from __future__ import annotations

import json

import pytest
from auth_world import aw  # noqa: F401
from idp import Idp

from dpe_api.auth_realms.ssrf import SafeFetcher, SsrfError

PUBLIC = "93.184.216.34"


def _fetcher(resolved=(PUBLIC,), status=200, body=b'{"ok": true}', calls=None):
    def resolver(host, port):
        return list(resolved)

    def transport(host, ip, port, path, timeout, max_bytes, deadline):
        if calls is not None:
            calls.append((host, ip, port, path))
        return status, body

    return SafeFetcher(resolver=resolver, transport=transport, max_bytes=100)


@pytest.mark.parametrize("url", [
    "http://idp.example.test/.well-known/openid-configuration",       # not https
    "ftp://idp.example.test/x",
    "https://user:pw@idp.example.test/x",                              # credentials in the URL
    "https://10.0.0.5/x", "https://192.168.1.10/x", "https://172.16.0.1/x",   # private
    "https://127.0.0.1/x", "https://[::1]/x", "https://localhost./x",            # loopback
    "https://169.254.169.254/latest/meta-data", "https://[fe80::1]/x",          # link-local, metadata
    "https://[::ffff:10.0.0.1]/x", "https://[::ffff:169.254.169.254]/x",        # IPv6-mapped private
    "https://[fd00::1]/x", "https://100.64.0.1/x", "https://0.0.0.0/x",          # unique local, CGNAT, unspecified
    "https:///nohost", "", "https://idp.example.test:notaport/x",
])
def test_unsafe_urls_are_rejected(url):
    fetcher = SafeFetcher(resolver=lambda host, port: ["127.0.0.1"] if host == "localhost." else [PUBLIC],
                          transport=lambda *a: (200, b"{}"))
    with pytest.raises(SsrfError) as caught:
        fetcher.get_json(url)
    assert url not in str(caught.value) or url == ""


@pytest.mark.parametrize("addresses", [["10.1.2.3"], ["127.0.0.1"], ["169.254.169.254"], ["::1"], ["::ffff:10.0.0.1"],
                                       [PUBLIC, "10.1.2.3"], []])
def test_dns_answers_with_a_non_public_address_are_rejected(addresses):
    calls: list = []
    with pytest.raises(SsrfError):
        _fetcher(resolved=addresses, calls=calls).get_json("https://idp.example.test/x")
    assert calls == []  # nothing was sent


def test_redirects_oversize_and_bad_bodies_are_rejected():
    for status in (301, 302, 307):
        with pytest.raises(SsrfError):
            _fetcher(status=status).get_json("https://idp.example.test/x")
    with pytest.raises(SsrfError):
        _fetcher(status=500).get_json("https://idp.example.test/x")
    with pytest.raises(SsrfError):
        _fetcher(body=b"x" * 101).get_json("https://idp.example.test/x")
    with pytest.raises(SsrfError):
        _fetcher(body=b"<html>").get_json("https://idp.example.test/x")


def test_a_public_https_host_is_fetched_through_the_checked_address():
    calls: list = []
    assert _fetcher(calls=calls).get_json("https://idp.example.test:8443/a?b=1") == {"ok": True}
    assert calls == [("idp.example.test", PUBLIC, 8443, "/a?b=1")]


def test_transport_errors_do_not_leak_text():
    def boom(*args):
        raise OSError("connect to 10.9.9.9 failed with secret-token-abc")

    with pytest.raises(SsrfError) as caught:
        SafeFetcher(resolver=lambda h, p: [PUBLIC], transport=boom).get_json("https://idp.example.test/x")
    assert "secret-token-abc" not in str(caught.value) and "10.9.9.9" not in str(caught.value)


def test_realm_create_rejects_unsafe_urls_and_test_connection_reports_without_secrets(aw):
    c, a = aw.client, aw.headers("a")
    for bad in ("http://idp.example.test", "https://10.0.0.1", "https://u:p@idp.example.test"):
        resp = c.post("/v1/auth/realms", json={"type": "oidc", "name": "bad", "config": {
            "issuer": bad, "audience": "aud-x"}}, headers=a)
        assert resp.status_code == 422, bad
    idp = Idp()
    idp.publish(aw.fetcher)
    realm = c.post("/v1/auth/realms", headers=a, json={"type": "oidc", "name": "corp", "config": {
        "issuer": idp.issuer, "audience": "aud-t", "client_id": "dpe-console"}}).json()
    sample = idp.token("aud-t")
    ok = c.post(f"/v1/auth/realms/{realm['id']}/test", json={"token": sample}, headers=a)
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert [x["name"] for x in ok.json()["checks"]] == ["discovery", "jwks", "sample_token"]
    for forbidden in (sample, idp.jwk["n"], idp.pem, "kid"):
        assert forbidden not in ok.text
    bad_token = c.post(f"/v1/auth/realms/{realm['id']}/test", json={"token": idp.token("wrong-aud")}, headers=a).json()
    assert bad_token["ok"] is False and bad_token["checks"][-1] == {"name": "sample_token", "ok": False}
    aw.fetcher.documents[idp.issuer + "/.well-known/openid-configuration"] = SsrfError("10.0.0.1 secret-xyz")
    down = c.post(f"/v1/auth/realms/{realm['id']}/test", json={}, headers=a)
    assert down.json() == {"ok": False, "checks": [{"name": "discovery", "ok": False}]}
    assert "secret-xyz" not in down.text and "10.0.0.1" not in down.text
    aw.fetcher.documents[idp.issuer + "/.well-known/openid-configuration"] = {"issuer": "https://other.test.invalid",
                                                                              "jwks_uri": idp.issuer + "/keys"}
    assert c.post(f"/v1/auth/realms/{realm['id']}/test", json={}, headers=a).json()["ok"] is False


def test_raw_secrets_in_realm_config_are_refused(aw):
    idp = Idp()
    resp = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={"type": "oidc", "name": "s", "config": {
        "issuer": idp.issuer, "audience": "aud-s", "client_secret": "plain-text-value"}})
    assert resp.status_code == 422 and "plain-text-value" not in resp.text
    ref = {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{aw.tenant_ids['b']}/x", "scope": aw.tenant_ids["b"]}
    foreign = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={"type": "oidc", "name": "s2", "config": {
        "issuer": idp.issuer, "audience": "aud-s2", "client_secret": ref}})
    assert foreign.status_code == 422
    own = {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{aw.tenant_ids['a']}/idp", "scope": aw.tenant_ids["a"]}
    good = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={"type": "oidc", "name": "s3", "config": {
        "issuer": idp.issuer, "audience": "aud-s3", "client_secret": own}})
    assert good.status_code == 201 and json.loads(good.text)["config"]["client_secret"] == own
