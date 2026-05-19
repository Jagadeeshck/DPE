import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None


class DPEConfigError(ValueError):
    """Raised when configuration loading or validation fails."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


ALLOWED_PROVIDERS = {"aws", "gcp", "azure"}
ALLOWED_CONFIG_MGMT = {"ansible", "puppet", "scripts", "shell", "bash"}
REQUIRED_FIELDS = {"cloud_provider", "data_platforms", "configuration_management"}


def load_config(path: str | Path) -> dict[str, Any]:
    content = Path(path).read_text(encoding="utf-8")
    if yaml is not None:
        data = yaml.safe_load(content)
    else:
        data = json.loads(content)
    if not isinstance(data, dict):
        raise DPEConfigError("Configuration root must be an object/dictionary.")
    return data


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    missing = sorted(REQUIRED_FIELDS - set(config.keys()))
    if missing:
        errors.append(f"Missing required top-level fields: {', '.join(missing)}")

    provider = config.get("cloud_provider")
    if provider not in ALLOWED_PROVIDERS:
        errors.append("cloud_provider must be one of: aws, gcp, azure")

    data_platforms = config.get("data_platforms")
    if not isinstance(data_platforms, dict):
        errors.append("data_platforms must be a dictionary/object")

    config_mgmt = str(config.get("configuration_management", "")).lower()
    if config_mgmt not in ALLOWED_CONFIG_MGMT:
        errors.append("configuration_management must be one of: ansible, puppet, scripts, shell, bash")

    if errors:
        raise DPEConfigError("Configuration validation failed", errors)
    return config
