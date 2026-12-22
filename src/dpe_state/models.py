"""Result and error types of the state backend layer (docs/contracts/state-backend.md)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    message: str = ""


@dataclass(frozen=True)
class BackendCheck:
    """Outcome of ``StateBackend.verify``. Access, lock and encryption are reported separately (invariant 6)."""
    access: CheckResult
    lock: CheckResult
    encryption: CheckResult

    @property
    def passed(self) -> bool:
        return self.access.ok and self.lock.ok and self.encryption.ok


@dataclass(frozen=True)
class LockHandle:
    """A held state lock. ``token`` is opaque and non-secret."""
    state_key: str
    token: str


class StateBackendError(Exception):
    """Base class. Messages never carry secret values."""


class LockUnavailableError(StateBackendError):
    """The state lock is held by someone else (retryable)."""


class BackendUnreachableError(StateBackendError):
    """The backend could not be reached or answered with an error (retryable)."""


class StrategyNotAllowedError(StateBackendError):
    """The strategy is not allowed in this mode (platform_managed outside development mode or a PoC tenant)."""


class InvalidBackendConfigError(StateBackendError, ValueError):
    """The backend config has an unknown, missing or secret-looking key or value."""
