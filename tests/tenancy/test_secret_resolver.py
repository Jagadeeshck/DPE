from __future__ import annotations

import pytest

from dpe.secrets import (
    Redactor,
    SecretBackendUnavailable,
    SecretResolver,
    SecretScopeError,
    SecretValue,
)
from dpe_store.models import SecretRef

PLACEHOLDER = "unit-test-placeholder-value"


class FakeBackend:
    def fetch(self, name: str) -> str:
        return PLACEHOLDER


def _ref(backend: str = "aws-secretsmanager", scope: str = "t1") -> SecretRef:
    return SecretRef(backend=backend, name="dpe/x", scope=scope)


def test_secret_value_hides_value() -> None:
    value = SecretValue(PLACEHOLDER)
    assert PLACEHOLDER not in repr(value)
    assert PLACEHOLDER not in str(value)
    assert PLACEHOLDER not in f"{value} {value!r}"
    assert value.reveal() == PLACEHOLDER


def test_scope_mismatch_refused_without_value_in_message() -> None:
    resolver = SecretResolver({"aws-secretsmanager": FakeBackend()})
    with pytest.raises(SecretScopeError) as exc:
        resolver.resolve(_ref(scope="other"), "t1")
    assert PLACEHOLDER not in str(exc.value)


def test_resolves_for_owning_tenant() -> None:
    resolver = SecretResolver({"aws-secretsmanager": FakeBackend()})
    assert resolver.resolve(_ref(), "t1").reveal() == PLACEHOLDER


def test_env_backend_refused_outside_dev_mode(monkeypatch) -> None:
    monkeypatch.setenv("DPE_TEST_SECRET", PLACEHOLDER)
    ref = SecretRef(backend="env", name="DPE_TEST_SECRET", scope="t1")
    with pytest.raises(SecretBackendUnavailable):
        SecretResolver({}).resolve(ref, "t1")
    assert SecretResolver({}, dev_mode=True).resolve(ref, "t1").reveal() == PLACEHOLDER


def test_unconfigured_cloud_backend_unavailable() -> None:
    with pytest.raises(SecretBackendUnavailable):
        SecretResolver({}).resolve(_ref("gcp-secretmanager"), "t1")


def test_backend_failure_message_has_no_value() -> None:
    class Broken:
        def fetch(self, name: str) -> str:
            raise RuntimeError(PLACEHOLDER)

    with pytest.raises(SecretBackendUnavailable) as exc:
        SecretResolver({"aws-secretsmanager": Broken()}).resolve(_ref(), "t1")
    assert PLACEHOLDER not in str(exc.value)


def test_redactor_masks_registered_values_and_sensitive_keys() -> None:
    redactor = Redactor()
    redactor.register(SecretValue(PLACEHOLDER))
    assert PLACEHOLDER not in redactor.redact_text(f"failed with {PLACEHOLDER}")
    out = redactor.redact_mapping({"api_token": "abc", "note": f"x {PLACEHOLDER}", "nested": {"password": "p"}})
    assert out["api_token"] == "[REDACTED]"
    assert out["nested"]["password"] == "[REDACTED]"
    assert PLACEHOLDER not in out["note"]
