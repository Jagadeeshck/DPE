"""Secret validation, resolution, and redaction helpers."""

from __future__ import annotations

import os
import re
from typing import Any

SUPPORTED_SECRET_REF_SCHEMES = (
    "aws-secretsmanager://",
    "gcp-secretmanager://",
    "azure-keyvault://",
)

PLACEHOLDER_SECRET_VALUES = {
    "changeme",
    "change-me",
    "password",
    "admin",
    "secret",
    "example",
    "chang3me!",
}

_ENV_VAR_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_SENSITIVE_KEY_MARKERS = ("password", "secret", "token", "key")


def is_secret_mapping(value: object) -> bool:
    return isinstance(value, dict) and (
        "secret_ref" in value or "value_from_env" in value
    )


def _is_placeholder_secret(value: str) -> bool:
    return value.strip().lower() in PLACEHOLDER_SECRET_VALUES


def _validate_env_var_name(env_name: str, field_path: str) -> None:
    if not env_name or not _ENV_VAR_PATTERN.fullmatch(env_name):
        raise ValueError(
            f"{field_path} must use a valid environment variable name in value_from_env."
        )


def validate_secret_field(value: object, field_path: str, allow_plaintext: bool = False) -> None:
    if isinstance(value, dict):
        keys = set(value.keys())
        allowed = {"secret_ref", "value_from_env"}
        if not keys or not keys.issubset(allowed) or len(keys) != 1:
            raise ValueError(
                f"{field_path} must contain exactly one of: secret_ref, value_from_env."
            )

        if "secret_ref" in value:
            secret_ref = value["secret_ref"]
            if not isinstance(secret_ref, str) or not secret_ref.strip():
                raise ValueError(f"{field_path}.secret_ref must be a non-empty string.")
            if not secret_ref.startswith(SUPPORTED_SECRET_REF_SCHEMES):
                raise ValueError(
                    f"{field_path}.secret_ref must start with one of: "
                    f"{', '.join(SUPPORTED_SECRET_REF_SCHEMES)}"
                )
            return

        env_name = value["value_from_env"]
        if not isinstance(env_name, str):
            raise ValueError(f"{field_path}.value_from_env must be a string.")
        _validate_env_var_name(env_name, field_path)
        return

    if isinstance(value, str):
        if _is_placeholder_secret(value):
            raise ValueError(f"{field_path} contains a disallowed placeholder secret value.")
        if not allow_plaintext:
            raise ValueError(
                f"{field_path} must be a secret mapping unless allow_plaintext_secrets is true."
            )
        return

    raise ValueError(f"{field_path} must be a string or a secret mapping.")


def resolve_secret_value(value: object, field_path: str, allow_plaintext: bool = False) -> str:
    validate_secret_field(value, field_path, allow_plaintext=allow_plaintext)

    if isinstance(value, str):
        return value

    if not isinstance(value, dict):
        raise ValueError(f"{field_path} must be a string or a secret mapping.")

    if "value_from_env" in value:
        env_name = value["value_from_env"]
        env_value = os.environ.get(env_name)
        if env_value is None or env_value == "":
            raise ValueError(
                f"{field_path} references environment variable {env_name}, but it is not set."
            )
        return env_value

    raise ValueError(
        "Secret reference resolution is not implemented yet. "
        "Use value_from_env for local deployments or add a cloud secret resolver."
    )


def redact_sensitive_mapping(mapping: dict) -> dict:
    redacted: dict[str, Any] = {}
    for key, value in mapping.items():
        if any(marker in str(key).lower() for marker in _SENSITIVE_KEY_MARKERS):
            redacted[key] = "[REDACTED]"
            continue
        if isinstance(value, dict):
            redacted[key] = redact_sensitive_mapping(value)
        else:
            redacted[key] = value
    return redacted
