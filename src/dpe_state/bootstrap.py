"""Per-cloud state bootstrap module references (terraform/<cloud>/modules/state_bootstrap)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BootstrapRef:
    provider_id: str
    module_path: str  # relative to the repository root
    outputs: tuple[str, ...]  # names declared in the module's outputs.tf
    description: str


_REFS: dict[str, BootstrapRef] = {
    "aws": BootstrapRef("aws", "terraform/aws/modules/state_bootstrap", ("bucket", "lock_table"),
                        "S3 bucket and DynamoDB lock table in the tenant account"),
    "gcp": BootstrapRef("gcp", "terraform/gcp/modules/state_bootstrap", ("bucket",),
                        "GCS bucket in the tenant project (GCS locks natively)"),
    "azure": BootstrapRef("azure", "terraform/azure/modules/state_bootstrap",
                          ("storage_account_name", "container_name"),
                          "Storage account and blob container in the tenant subscription"),
}


def bootstrap_reference(provider_id: str) -> BootstrapRef:
    """Return the bootstrap module for ``provider_id``. Raises ``KeyError`` for an unknown provider."""
    try:
        return _REFS[provider_id]
    except KeyError:
        raise KeyError(f"no state bootstrap module for provider '{provider_id}'") from None
