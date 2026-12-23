"""State backends, state keys and working directories (docs/contracts/state-backend.md)."""
from __future__ import annotations

from dpe_state.activation import ModePolicy, activate_backend, status_from_check, tenant_is_poc
from dpe_state.aws_storage import AwsStorageClient
from dpe_state.backends import (
    BackendDeps, PlatformManagedBackend, PlatformStateStore, StateBackend, StorageClient, TenantAccountBackend,
    TfcClient, TfcWorkspaceBackend, build_backend,
)
from dpe_state.bootstrap import BootstrapRef, bootstrap_reference
from dpe_state.config import validate_backend_config
from dpe_state.keys import DEFAULT_WORK_ROOT, InvalidIdentifierError, state_key, work_dir
from dpe_state.models import (
    BackendCheck, BackendUnreachableError, CheckResult, InvalidBackendConfigError, LockHandle, LockUnavailableError,
    StateBackendError, StrategyNotAllowedError,
)

__all__ = [
    "AwsStorageClient", "BackendCheck", "BackendDeps", "BackendUnreachableError", "BootstrapRef", "CheckResult",
    "DEFAULT_WORK_ROOT",
    "InvalidBackendConfigError", "InvalidIdentifierError", "LockHandle", "LockUnavailableError", "ModePolicy",
    "PlatformManagedBackend", "PlatformStateStore", "StateBackend", "StateBackendError", "StorageClient",
    "StrategyNotAllowedError", "TenantAccountBackend", "TfcClient", "TfcWorkspaceBackend", "activate_backend",
    "bootstrap_reference", "build_backend", "state_key", "status_from_check", "tenant_is_poc",
    "validate_backend_config", "work_dir",
]
