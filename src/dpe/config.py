"""Configuration loading and validation for DPE deployments."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dpe.secrets import validate_secret_field

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - exercised only when PyYAML is absent
    yaml = None


SUPPORTED_CLOUD_PROVIDERS = {"aws", "gcp", "azure"}
SUPPORTED_CONFIGURATION_MANAGEMENT = {"ansible", "puppet", "scripts", "shell", "bash"}
REQUIRED_TOP_LEVEL_FIELDS = ("cloud_provider", "data_platforms", "configuration_management")


SECRET_FIELD_BY_PROVIDER = {
    "aws": "rdbms_password",
    "gcp": "rdbms_password",
    "azure": "rdbms_admin_password",
}


class DPEConfigError(ValueError):
    """Raised when a deployment configuration is missing or invalid."""

    def __init__(self, message: str, errors: list[dict[str, str]] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [{"field": "config", "message": message}]


def load_config(path: str | Path) -> dict[str, Any]:
    """Load and validate a YAML or JSON configuration file."""

    config_path = Path(path)
    try:
        content = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DPEConfigError(f"Unable to read config file {config_path}: {exc}") from exc

    try:
        if yaml is not None:
            parsed = yaml.safe_load(content)
        else:
            parsed = json.loads(content)
    except Exception as exc:
        raise DPEConfigError(f"Unable to parse config file {config_path}: {exc}") from exc

    if parsed is None:
        parsed = {}
    if not isinstance(parsed, dict):
        raise DPEConfigError("Configuration root must be an object")

    return validate_config(parsed)


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    """Validate a parsed DPE configuration and return it unchanged on success."""

    errors: list[dict[str, str]] = []

    for field in REQUIRED_TOP_LEVEL_FIELDS:
        if field not in config:
            errors.append({"field": field, "message": "This top-level field is required."})

    provider = config.get("cloud_provider")
    if provider is not None and provider not in SUPPORTED_CLOUD_PROVIDERS:
        errors.append(
            {
                "field": "cloud_provider",
                "message": "Must be one of: aws, gcp, azure.",
            }
        )

    data_platforms = config.get("data_platforms")
    if data_platforms is not None and not isinstance(data_platforms, dict):
        errors.append({"field": "data_platforms", "message": "Must be a dictionary/object."})

    config_tool = config.get("configuration_management")
    if isinstance(config_tool, str):
        normalized_tool = config_tool.lower()
        if normalized_tool not in SUPPORTED_CONFIGURATION_MANAGEMENT:
            errors.append(
                {
                    "field": "configuration_management",
                    "message": "Must be one of: ansible, puppet, scripts, shell, bash.",
                }
            )
    elif config_tool is not None:
        errors.append({"field": "configuration_management", "message": "Must be a string."})

    provider_name = provider if isinstance(provider, str) else None
    if provider_name in SECRET_FIELD_BY_PROVIDER:
        provider_config = config.get(provider_name)
        if not isinstance(provider_config, dict):
            errors.append({
                "field": provider_name,
                "message": f"{provider_name} section must be an object.",
            })
        else:
            secret_field = SECRET_FIELD_BY_PROVIDER[provider_name]
            field_path = f"{provider_name}.{secret_field}"
            if secret_field not in provider_config:
                errors.append({
                    "field": field_path,
                    "message": "This field is required for the selected cloud_provider.",
                })
            else:
                try:
                    validate_secret_field(
                        provider_config[secret_field],
                        field_path=field_path,
                        allow_plaintext=bool(config.get("allow_plaintext_secrets", False)),
                    )
                except ValueError as exc:
                    errors.append({"field": field_path, "message": str(exc)})

    if errors:
        raise DPEConfigError("Invalid DPE configuration", errors)

    return config
