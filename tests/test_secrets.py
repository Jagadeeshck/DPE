from __future__ import annotations

import pytest

from dpe.secrets import (
    redact_sensitive_mapping,
    resolve_secret_value,
    validate_secret_field,
)


def test_valid_secret_ref_passes_validation() -> None:
    validate_secret_field(
        {"secret_ref": "aws-secretsmanager://dpe/dev/rdbms/password"},
        "aws.rdbms_password",
    )


def test_unsupported_secret_ref_scheme_fails_validation() -> None:
    with pytest.raises(ValueError, match="must start with one of"):
        validate_secret_field({"secret_ref": "vault://secret/path"}, "aws.rdbms_password")


def test_missing_env_var_raises_resolution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DPE_RDBMS_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="but it is not set"):
        resolve_secret_value(
            {"value_from_env": "DPE_RDBMS_PASSWORD"},
            "aws.rdbms_password",
        )


def test_placeholder_fails_even_when_plaintext_allowed() -> None:
    with pytest.raises(ValueError, match="disallowed placeholder"):
        validate_secret_field("Chang3me!", "aws.rdbms_password", allow_plaintext=True)


def test_redact_sensitive_mapping() -> None:
    redacted = redact_sensitive_mapping(
        {
            "rdbms_password": "value",
            "nested": {"api_token": "x", "client_key": "y", "plain": "z"},
            "safe_field": "ok",
        }
    )
    assert redacted["rdbms_password"] == "[REDACTED]"
    assert redacted["nested"]["api_token"] == "[REDACTED]"
    assert redacted["nested"]["client_key"] == "[REDACTED]"
    assert redacted["nested"]["plain"] == "z"
    assert redacted["safe_field"] == "ok"
