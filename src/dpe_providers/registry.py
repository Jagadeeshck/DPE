"""ProviderRegistry (docs/contracts/provider-contract.md invariants 1 and 9)."""

from __future__ import annotations

from dpe_providers.contract import CONTRACT_VERSION, ProviderAdapter, ProviderInfo


class DuplicateProviderError(ValueError):
    pass


class UnsupportedContractVersionError(ValueError):
    pass


class UnknownProviderError(KeyError):
    pass


def _major(version: str) -> str:
    return str(version).split(".", 1)[0]


class ProviderRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        pid = adapter.provider_id
        if _major(adapter.contract_version) != _major(CONTRACT_VERSION):
            raise UnsupportedContractVersionError(
                f"provider '{pid}' implements contract {adapter.contract_version}; "
                f"registry supports major version {_major(CONTRACT_VERSION)}"
            )
        if pid in self._adapters:
            raise DuplicateProviderError(f"provider '{pid}' is already registered")
        self._adapters[pid] = adapter

    def get(self, provider_id: str) -> ProviderAdapter:
        try:
            return self._adapters[provider_id]
        except KeyError:
            raise UnknownProviderError(f"unknown provider '{provider_id}'") from None

    def list(self) -> list[ProviderInfo]:
        return [
            ProviderInfo(a.provider_id, a.contract_version, tuple(a.capabilities()),
                         getattr(a, "validated", False) is True)
            for _, a in sorted(self._adapters.items())
        ]
