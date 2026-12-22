"""DPE state store: tenant-bound repositories (docs/contracts/repository.md)."""

from __future__ import annotations

from dpe_store.memory import InMemoryRepository, TenantSuspendedError
from dpe_store.protocol import (
    ConflictError,
    ImmutableRecordError,
    InvalidTransitionError,
    Repository,
    StoreError,
    TenantRepository,
)

__all__ = [
    "ConflictError",
    "ImmutableRecordError",
    "InMemoryRepository",
    "InvalidTransitionError",
    "Repository",
    "StoreError",
    "TenantRepository",
    "TenantSuspendedError",
]
