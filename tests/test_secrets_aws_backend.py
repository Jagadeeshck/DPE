from __future__ import annotations

import sys
from dataclasses import dataclass

import pytest
from hypothesis import given, settings, strategies as st

from dpe.secrets import (
    AwsSecretsManagerBackend,
    SecretBackendDependencyMissing,
    SecretBackendUnavailable,
    SecretResolver,
    SecretScopeError,
    SecretValue,
)

SENTINEL = "sentinel-value-9f3a1c"


@dataclass(frozen=True)
class Ref:
    backend: str
    name: str
    scope: str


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


def _resolver(client: FakeSecretsClient) -> SecretResolver:
    return SecretResolver({"aws-secretsmanager": AwsSecretsManagerBackend(client_factory=lambda: client)})


def test_resolves_through_resolver_and_redacts():
    client = FakeSecretsClient()
    value = _resolver(client).resolve(Ref("aws-secretsmanager", "dpe/acme/token", "acme"), "acme")
    assert isinstance(value, SecretValue)
    assert value.reveal() == SENTINEL
    assert repr(value) == "[REDACTED]" and str(value) == "[REDACTED]"
    assert client.calls == ["dpe/acme/token"]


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
        _resolver(client).resolve(Ref("aws-secretsmanager", "dpe/x", other), tenant)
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
    "client, name",
    [
        (FakeSecretsClient(error=_nested_error()), "dpe/a"),
        (FakeSecretsClient(error=Exception(f"ThrottlingException: Rate exceeded {SENTINEL}")), "dpe/a"),
        (FakeSecretsClient(), "bad name with spaces"),
        (FakeSecretsClient(), "x" * 513),
        (FakeSecretsClient(response={"SecretBinary": SENTINEL.encode()}), "dpe/a"),
    ],
)
def test_failures_do_not_leak(client, name):
    backend = AwsSecretsManagerBackend(client_factory=lambda: client)
    with pytest.raises(SecretBackendUnavailable) as direct:
        backend.fetch(name)
    _assert_clean(direct.value)
    with pytest.raises(SecretBackendUnavailable) as via:
        SecretResolver({"aws-secretsmanager": backend}).resolve(Ref("aws-secretsmanager", name, "acme"), "acme")
    _assert_clean(via.value)


def test_invalid_name_never_calls_client():
    client = FakeSecretsClient()
    with pytest.raises(SecretBackendUnavailable):
        AwsSecretsManagerBackend(client_factory=lambda: client).fetch("a\nb")
    assert client.calls == []


def test_missing_boto3_message_survives_resolver(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    resolver = SecretResolver({"aws-secretsmanager": AwsSecretsManagerBackend(region="us-east-1")})
    with pytest.raises(SecretBackendDependencyMissing) as info:
        resolver.resolve(Ref("aws-secretsmanager", "dpe/a", "acme"), "acme")
    assert "boto3 is not installed" in str(info.value)
    assert info.value.__cause__ is None


def test_env_backend_still_refused_outside_dev_mode():
    resolver = SecretResolver({})
    with pytest.raises(SecretBackendUnavailable):
        resolver.resolve(Ref("env", "SOME_VAR", "acme"), "acme")
