"""Which hosts and addresses the ServiceNow integration may reach, and that redirects are never followed."""

from __future__ import annotations
import pytest
from dpe_api.governance.servicenow import client as client_module
from dpe_api.governance.servicenow.client import SafeHttpsTransport
from dpe_api.governance.servicenow.hosts import ALLOWLIST_ENV, address_blocked, host_allowed, url_host_allowed


@pytest.mark.parametrize(
    "host",
    ["acme.service-now.com", "ACME.Service-Now.com", "a.b.service-now.com", "acme.service-now.com."],
)
def test_service_now_hosts_are_allowed(host) -> None:
    assert host_allowed(host, ())


@pytest.mark.parametrize(
    "host",
    [
        "service-now.com",
        "evil-service-now.com",
        "acme.service-now.com.evil.example",
        "localhost",
        "10.0.0.5",
        "127.0.0.1",
        "169.254.169.254",
        "[fd00:ec2::254]",
        "internal.corp.example",
        "",
    ],
)
def test_other_hosts_are_refused_without_an_allowlist(host) -> None:
    assert not host_allowed(host, ())


def test_platform_allowlist_adds_exact_hosts_and_suffix_patterns(monkeypatch) -> None:
    monkeypatch.setenv(ALLOWLIST_ENV, "sn.example.org, *.snow.example.net")
    assert host_allowed("sn.example.org") and host_allowed("x.snow.example.net")
    assert not host_allowed("snow.example.net") and not host_allowed("other.example.org")
    assert not host_allowed("10.0.0.5")  # an IP literal never passes, even from a configured list
    monkeypatch.delenv(ALLOWLIST_ENV)
    assert not host_allowed("sn.example.org") and url_host_allowed("https://acme.service-now.com/x")


@pytest.mark.parametrize(
    "address",
    [
        "10.1.2.3",
        "172.16.0.9",
        "192.168.1.1",
        "127.0.0.1",
        "169.254.169.254",
        "169.254.0.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fd00:ec2::254",
        "fe80::1",
        "::ffff:10.0.0.1",
        "not-an-ip",
    ],
)
def test_non_global_addresses_are_blocked(address) -> None:
    assert address_blocked(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "52.1.2.3", "2606:4700::1111"])
def test_global_addresses_are_not_blocked(address) -> None:
    assert not address_blocked(address)


def test_integration_route_returns_422_for_a_host_that_is_not_allowed(world) -> None:
    def put(url: str):
        body = {
            "instance_url": url,
            "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]},
        }
        return world.client.put("/v1/integrations/servicenow", json=body, headers=world.headers("a"))

    for url in ("https://10.0.0.5", "https://localhost", "https://169.254.169.254", "https://sn.internal.example"):
        resp = put(url)
        assert resp.status_code == 422 and resp.json()["detail"]["code"] == "servicenow_host_not_allowed", url
    assert put("https://acme.service-now.com").status_code == 200


def test_route_accepts_a_platform_allowlisted_host(world, monkeypatch) -> None:
    monkeypatch.setenv(ALLOWLIST_ENV, "sn.example.org")
    body = {
        "instance_url": "https://sn.example.org",
        "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]},
    }
    assert world.client.put("/v1/integrations/servicenow", json=body, headers=world.headers("a")).status_code == 200


# Transport -------------------------------------------------------------------------------------------------


def test_transport_refuses_a_host_that_is_not_allowed_before_any_connection(monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("no connection may be opened")

    monkeypatch.setattr(client_module, "_PinnedHTTPSConnection", boom)
    for url in ("https://10.0.0.5/x", "https://localhost/x", "http://acme.service-now.com/x"):
        with pytest.raises(OSError):
            SafeHttpsTransport(()).request("GET", url, {}, None)


def test_connect_checks_every_resolved_address(monkeypatch) -> None:
    def resolves(addresses):
        return lambda host, port, **kw: [(2, 1, 6, "", (a, port)) for a in addresses]

    connection = client_module._PinnedHTTPSConnection("acme.service-now.com", 443)
    opened = []
    monkeypatch.setattr(client_module.socket, "create_connection", lambda *a, **k: opened.append(a) or pytest.fail())
    for addresses in (["10.0.0.5"], ["52.1.2.3", "169.254.169.254"], ["fd00::1"], []):  # DNS rebinding, mixed answers
        monkeypatch.setattr(client_module.socket, "getaddrinfo", resolves(addresses))
        with pytest.raises(OSError):
            connection.connect()
    assert opened == []


def test_connect_uses_the_checked_address_and_keeps_the_host_name_for_tls(monkeypatch) -> None:
    seen = {}

    class FakeContext:
        def wrap_socket(self, sock, server_hostname):
            seen["sni"] = server_hostname
            return "tls-socket"

    monkeypatch.setattr(
        client_module.socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", ("52.1.2.3", port))]
    )
    monkeypatch.setattr(client_module.socket, "create_connection", lambda addr, timeout: seen.setdefault("addr", addr))
    monkeypatch.setattr(client_module.ssl, "create_default_context", lambda: FakeContext())
    connection = client_module._PinnedHTTPSConnection("acme.service-now.com", 443)
    connection.connect()
    assert seen == {"addr": ("52.1.2.3", 443), "sni": "acme.service-now.com"} and connection.sock == "tls-socket"


def test_redirects_are_returned_not_followed(monkeypatch) -> None:
    created = []

    class Response:
        status = 302

        def read(self):
            return b""

    class FakeConnection:
        def __init__(self, host, port, timeout):
            created.append((host, port))

        def request(self, method, path, body, headers):
            self.sent = (method, path, headers)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(client_module, "_PinnedHTTPSConnection", FakeConnection)
    status, payload = SafeHttpsTransport(()).request(
        "GET",
        "https://acme.service-now.com/api/now/table/change_request?sysparm_limit=1",
        {"Authorization": "Bearer t"},
        None,
    )
    assert (status, payload) == (302, {}) and created == [("acme.service-now.com", 443)]
