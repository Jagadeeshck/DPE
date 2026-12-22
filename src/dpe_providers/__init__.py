"""DPE provider adapters (contract: docs/contracts/provider-contract.md)."""

from __future__ import annotations

from dpe_providers.registry import ProviderRegistry


def default_registry() -> ProviderRegistry:
    """Return a new registry holding every shipped adapter."""
    from dpe_providers.aws import AwsAdapter
    from dpe_providers.azure import AzureAdapter
    from dpe_providers.gcp import GcpAdapter

    registry = ProviderRegistry()
    registry.register(AwsAdapter())
    registry.register(GcpAdapter())
    registry.register(AzureAdapter())
    return registry
