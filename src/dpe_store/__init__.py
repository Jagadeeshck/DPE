"""DPE state store: tenant-bound repositories (docs/contracts/repository.md)."""

from __future__ import annotations

from dpe_store.memory import InMemoryRepository, TenantSuspendedError
from dpe_store.protocol import (
    ConflictError,
    ImmutableRecordError,
    InvalidTransitionError,
    QuotaExceededError,
    Repository,
    StoreError,
    TenantRepository,
    UnknownTenantError,
)

__all__ = [
    "ConflictError",
    "ImmutableRecordError",
    "InMemoryRepository",
    "InvalidTransitionError",
    "PostgresRepository",
    "QuotaExceededError",
    "Repository",
    "StoreError",
    "TenantRepository",
    "TenantSuspendedError",
    "UnknownTenantError",
]


def __getattr__(name: str):
    # Loaded lazily so in-memory use does not require the PostgreSQL driver.
    if name == "PostgresRepository":
        from dpe_store.postgres import PostgresRepository

        return PostgresRepository
    raise AttributeError(name)
