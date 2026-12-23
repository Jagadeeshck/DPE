from __future__ import annotations

import pytest

from dpe.secrets import (
    Redactor,
    SecretValue,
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


def test_redact_sensitive_mapping_recurses_into_lists_and_tuples() -> None:
    redacted = redact_sensitive_mapping(
        {"items": [{"password": "x", "plain": "z"}, [{"api_token": "y"}]], "pair": ({"secret": "w"},)}
    )
    assert redacted == {
        "items": [{"password": "[REDACTED]", "plain": "z"}, [{"api_token": "[REDACTED]"}]],
        "pair": [{"secret": "[REDACTED]"}],
    }


def test_scrub_text_masks_secret_shaped_text() -> None:
    redactor = Redactor()
    key_id = "AKIA" + "A" * 16
    pem = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"
    text = f"api_key=abcd1234 password: 'hunter2xyz' Authorization: Bearer abc.def-123456 {key_id} {pem}"
    scrubbed = redactor.scrub_text(text)
    for leaked in ("abcd1234", "hunter2xyz", "abc.def-123456", key_id, "abc\n"):
        assert leaked not in scrubbed
    assert scrubbed.count("[REDACTED]") >= 4


def test_redact_text_does_not_apply_patterns() -> None:
    assert Redactor().redact_text("api_key=abcd1234") == "api_key=abcd1234"


def test_scrub_masks_nested_values_and_registered_text() -> None:
    redactor = Redactor(["plain free text"])
    out = redactor.scrub({"note": "see plain free text", "db_password": "x", "items": [{"a": "token=abcd1234"}]})
    assert out == {"note": "see [REDACTED]", "db_password": "[REDACTED]", "items": [{"a": "token=[REDACTED]"}]}


def test_fork_leaves_the_parent_unchanged() -> None:
    parent = Redactor(["parent-value"])
    child = parent.fork([SecretValue("child-value"), "ab"])
    assert child.redact_text("parent-value child-value ab") == "[REDACTED] [REDACTED] ab"
    assert parent.redact_text("parent-value child-value") == "[REDACTED] child-value"
    assert parent._values == {"parent-value"}


def test_env_var_pattern_rejects_trailing_newline() -> None:
    from dpe.secrets import _ENV_VAR_PATTERN

    assert _ENV_VAR_PATTERN.fullmatch("DPE_TOKEN")
    assert _ENV_VAR_PATTERN.fullmatch("DPE_TOKEN\n") is None
