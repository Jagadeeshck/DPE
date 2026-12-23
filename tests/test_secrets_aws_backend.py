from __future__ import annotations

import sys
from dataclasses import dataclass

import pytest
from hypothesis import given, settings, strategies as st

from dpe.secrets import (
    TENANT_NAME_PREFIXES,
    AwsSecretsManagerBackend,
    SecretBackendDependencyMissing,
    SecretBackendUnavailable,
    SecretResolver,
    SecretScopeError,
    SecretValue,
)

SENTINEL = "sentinel-value-9f3a1c"
READER_ROLE = "arn:aws:iam::111111111111:role/dpe-secrets-reader"


@dataclass(frozen=True)
class Ref:
    backend: str
    name: str
    scope: str


def _name(tenant: str, leaf: str = "token") -> str:
    return f"dpe/tenants/{tenant}/{leaf}"


class FakeSecretsClient:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self._response = response if response is not None else {"SecretString": SENTINEL}
        self._error = error

    def get_secret_value(self, SecretId: str):
        self.calls.append(SecretId)
        if self._error is not None:
            raise self._error
        return self._response


class FakeSts:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def assume_role(self, **kwargs):
        self.calls.append(kwargs)
        return {"Credentials": {"AccessKeyId": "fake-key-id", "SecretAccessKey": "fake-secret-key",
                                "SessionToken": "fake-session-token"}}


def _backend(client: FakeSecretsClient, **kwargs) -> AwsSecretsManagerBackend:
    kwargs.setdefault("allow_ambient", True)
    return AwsSecretsManagerBackend(client_factory=lambda credentials: client, **kwargs)


def _resolver(client: FakeSecretsClient) -> SecretResolver:
    return SecretResolver({"aws-secretsmanager": _backend(client)}, name_prefixes=TENANT_NAME_PREFIXES)


def test_resolves_through_resolver_and_redacts():
    client = FakeSecretsClient()
    value = _resolver(client).resolve(Ref("aws-secretsmanager", _name("acme"), "acme"), "acme")
    assert isinstance(value, SecretValue)
    assert value.reveal() == SENTINEL
    assert repr(value) == "[REDACTED]" and str(value) == "[REDACTED]"
    assert client.calls == [_name("acme")]


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@settings(max_examples=100)
@given(
    tenant=st.text(alphabet="abcdefghij0123456789-", min_size=1, max_size=12),
    other=st.text(alphabet="abcdefghij0123456789-", min_size=1, max_size=12),
)
def test_scope_mismatch_refused_before_backend_call(tenant, other):
    if tenant == other:
        other = other + "x"
    client = FakeSecretsClient()
    with pytest.raises(SecretScopeError):
        _resolver(client).resolve(Ref("aws-secretsmanager", _name(other), other), tenant)
    assert client.calls == []


def _foreign_names(tenant: str, other: str, leaf: str) -> list[str]:
    return [
        _name(other, leaf), leaf, f"dpe/tenants/{tenant}", f"dpe/tenants/{tenant}/", f"dpe/{tenant}/{leaf}",
        f"dpe/tenants/{tenant}/../{other}/{leaf}", f"dpe/tenants/{tenant}x/{leaf}",
        f"arn:aws:secretsmanager:eu-west-1:111111111111:secret:{_name(tenant, leaf)}",
    ]


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@settings(max_examples=100)
@given(
    tenant=st.text(alphabet="abcdefghij0123456789-", min_size=1, max_size=12),
    other=st.text(alphabet="abcdefghij0123456789-", min_size=1, max_size=12),
    leaf=st.text(alphabet="abcdefghij0123456789_-", min_size=1, max_size=20),
)
def test_name_outside_the_tenant_namespace_never_reaches_the_client(tenant, other, leaf):
    if tenant == other:
        other = other + "x"
    for name in _foreign_names(tenant, other, leaf):
        client = FakeSecretsClient()
        with pytest.raises(SecretScopeError):  # the resolver refuses it
            _resolver(client).resolve(Ref("aws-secretsmanager", name, tenant), tenant)
        with pytest.raises(SecretScopeError):  # the backend refuses it too, even without the resolver check
            _backend(client).fetch_for_tenant(name, tenant)
        assert client.calls == []


def test_backend_without_a_tenant_binding_refuses_every_read():
    client = FakeSecretsClient()
    with pytest.raises(SecretBackendUnavailable):
        _backend(client).fetch(_name("acme"))
    assert client.calls == []


def test_resolver_without_name_prefixes_still_binds_the_backend():
    client = FakeSecretsClient()
    resolver = SecretResolver({"aws-secretsmanager": _backend(client)})
    with pytest.raises(SecretBackendUnavailable):
        resolver.resolve(Ref("aws-secretsmanager", _name("other"), "acme"), "acme")
    assert client.calls == []


def test_session_tag_carries_the_context_tenant():
    client, sts = FakeSecretsClient(), FakeSts()
    seen: list[dict] = []

    def factory(credentials):
        seen.append(dict(credentials or {}))
        return client

    backend = AwsSecretsManagerBackend(client_factory=factory, reader_role_arn=READER_ROLE, sts_factory=lambda r: sts)
    resolver = SecretResolver({"aws-secretsmanager": backend}, name_prefixes=TENANT_NAME_PREFIXES)
    assert resolver.resolve(Ref("aws-secretsmanager", _name("acme"), "acme"), "acme").reveal() == SENTINEL
    resolver.resolve(Ref("aws-secretsmanager", _name("globex"), "globex"), "globex")
    assert [(c["RoleArn"], c["Tags"]) for c in sts.calls] == [
        (READER_ROLE, [{"Key": "dpe_tenant", "Value": "acme"}]),
        (READER_ROLE, [{"Key": "dpe_tenant", "Value": "globex"}]),
    ]
    assert seen[0]["SessionToken"] == "fake-session-token" and len(seen) == 2


def test_credentials_of_one_tenant_are_not_reused_for_another():
    sts = FakeSts()
    backend = AwsSecretsManagerBackend(client_factory=lambda credentials: FakeSecretsClient(),
                                       reader_role_arn=READER_ROLE, sts_factory=lambda r: sts)
    backend.fetch_for_tenant(_name("acme"), "acme")
    backend.fetch_for_tenant(_name("acme", "other"), "acme")
    backend.fetch_for_tenant(_name("globex"), "globex")
    assert [c["Tags"][0]["Value"] for c in sts.calls] == ["acme", "globex"]


def test_no_reader_role_refuses_outside_dev_mode():
    client = FakeSecretsClient()
    backend = AwsSecretsManagerBackend(client_factory=lambda credentials: client, allow_ambient=False)
    with pytest.raises(SecretBackendUnavailable):
        backend.fetch_for_tenant(_name("acme"), "acme")
    assert client.calls == []


def _nested_error() -> Exception:
    try:
        try:
            raise RuntimeError(f"inner {SENTINEL}")
        except RuntimeError as inner:
            raise ValueError(f"outer {SENTINEL}") from inner
    except ValueError as exc:
        return exc


def _assert_clean(exc: BaseException) -> None:
    assert SENTINEL not in str(exc)
    assert SENTINEL not in repr(exc)
    assert all(SENTINEL not in str(a) for a in exc.args)
    assert exc.__cause__ is None
    assert exc.__context__ is None or exc.__suppress_context__


@pytest.mark.parametrize(
    "client",
    [
        FakeSecretsClient(error=_nested_error()),
        FakeSecretsClient(error=Exception(f"ThrottlingException: Rate exceeded {SENTINEL}")),
        FakeSecretsClient(response={"SecretBinary": SENTINEL.encode()}),
    ],
)
def test_failures_do_not_leak(client):
    name = _name("acme", "a")
    with pytest.raises(SecretBackendUnavailable) as direct:
        _backend(client).fetch_for_tenant(name, "acme")
    _assert_clean(direct.value)
    with pytest.raises(SecretBackendUnavailable) as via:
        SecretResolver({"aws-secretsmanager": _backend(client)}).resolve(Ref("aws-secretsmanager", name, "acme"), "acme")
    _assert_clean(via.value)


@pytest.mark.parametrize("leaf", ["bad name with spaces", "x" * 513, "a\nb"])
def test_invalid_name_never_calls_client(leaf):
    client = FakeSecretsClient()
    with pytest.raises(SecretScopeError):
        _backend(client).fetch_for_tenant(_name("acme", leaf), "acme")
    assert client.calls == []


def test_missing_boto3_message_survives_resolver(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    resolver = SecretResolver({"aws-secretsmanager": AwsSecretsManagerBackend(region="us-east-1", allow_ambient=True)})
    with pytest.raises(SecretBackendDependencyMissing) as info:
        resolver.resolve(Ref("aws-secretsmanager", _name("acme", "a"), "acme"), "acme")
    assert "boto3 is not installed" in str(info.value)
    assert info.value.__cause__ is None


def test_env_backend_still_refused_outside_dev_mode():
    resolver = SecretResolver({})
    with pytest.raises(SecretBackendUnavailable):
        resolver.resolve(Ref("env", "SOME_VAR", "acme"), "acme")


def test_name_inside_the_tenant_namespace_resolves():
    client = FakeSecretsClient()
    assert _resolver(client).resolve(Ref("aws-secretsmanager", _name("acme"), "acme"), "acme").reveal() == SENTINEL
    assert client.calls == [_name("acme")]
