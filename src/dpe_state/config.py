"""Validation of ``state_backends.config`` (invariant 4: no secrets, only bucket, table, workspace ids)."""
from __future__ import annotations

from typing import Any, Mapping

from dpe.secrets import Redactor, redact_sensitive_mapping
from dpe_state.models import InvalidBackendConfigError
from dpe_store.models import StateBackendStrategy

# strategy -> (required keys, optional keys). ``lock_table`` is the DynamoDB table (AWS) or the container (Azure).
_ALLOWED: dict[StateBackendStrategy, tuple[frozenset[str], frozenset[str]]] = {
    StateBackendStrategy.tenant_account: (frozenset({"bucket"}), frozenset({"lock_table", "region"})),
    StateBackendStrategy.tfc_workspace: (frozenset({"organization", "workspace"}), frozenset({"hostname"})),
    StateBackendStrategy.platform_managed: (frozenset(), frozenset()),
}


def validate_backend_config(strategy: StateBackendStrategy | str, config: Mapping[str, Any]) -> dict[str, str]:
    """Return a copy of ``config`` or raise ``InvalidBackendConfigError``."""
    try:
        strategy = StateBackendStrategy(strategy)
    except ValueError:
        raise InvalidBackendConfigError(f"unknown state backend strategy '{strategy}'") from None
    if not isinstance(config, Mapping):
        raise InvalidBackendConfigError("state backend config must be a mapping")
    plain = dict(config)
    if redact_sensitive_mapping(plain) != plain:
        raise InvalidBackendConfigError("state backend config must not hold secret-looking keys")
    required, optional = _ALLOWED[strategy]
    unknown = sorted(str(k) for k in plain if k not in required | optional)
    if unknown:
        raise InvalidBackendConfigError(f"unknown config keys for {strategy.value}: {', '.join(unknown)}")
    missing = sorted(required - plain.keys())
    if missing:
        raise InvalidBackendConfigError(f"missing config keys for {strategy.value}: {', '.join(missing)}")
    scrubber = Redactor()
    for key, value in plain.items():
        if not isinstance(value, str) or not value.strip():
            raise InvalidBackendConfigError(f"config value for '{key}' must be a non-empty string")
        if scrubber.scrub_text(value) != value:
            raise InvalidBackendConfigError(f"config value for '{key}' looks like a secret")
    return plain
