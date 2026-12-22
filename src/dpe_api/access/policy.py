"""Policy rules for access requests. Same result shape as ``dpe_api.policy_engine.evaluate``."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

from dpe.tenancy import TenantContext
from dpe_api.policy import PolicySeverity
from dpe_connectors.models import AccessMode, AccessScope

WIDE_SCOPE_OBJECTS = 10


class ExternalWritePolicy(Protocol):
    """Decides whether write mode is allowed on a production external platform (governance ``allow_external_write``)."""

    def allows(self, ctx: TenantContext, platform_id: str) -> bool: ...


class DenyExternalWrite:
    """Default until the governance profile is wired in: ``allow_external_write`` is false."""

    def allows(self, ctx: TenantContext, platform_id: str) -> bool:
        return False


@dataclass(frozen=True)
class AccessSubject:
    platform_id: str
    mode: AccessMode
    scope: AccessScope
    supported_modes: tuple[AccessMode, ...]
    integration_configured: bool
    production: bool
    external_write_allowed: bool

    @property
    def object_count(self) -> int:
        s = self.scope
        return len(s.databases) + len(s.schemas) + len(s.tables) + len(s.warehouses)


@dataclass(frozen=True)
class AccessRule:
    id: str
    severity: PolicySeverity
    remediation: str
    check: Callable[[AccessSubject], str | None]


def _write_production(s: AccessSubject) -> str | None:
    if s.mode == AccessMode.write and s.production and not s.external_write_allowed:
        return f"Write access to the production platform {s.platform_id} is not allowed by the governance profile."
    return None


def _mode_unsupported(s: AccessSubject) -> str | None:
    if s.mode not in s.supported_modes:
        return f"The connector for {s.platform_id} does not support {s.mode.value} access."
    return None


def _integration_missing(s: AccessSubject) -> str | None:
    if not s.integration_configured:
        return f"No admin credential is configured for {s.platform_id}; the grant cannot run until an admin sets one."
    return None


def _write_mode(s: AccessSubject) -> str | None:
    if s.mode == AccessMode.write:
        return "Write access was requested; review the plan preview before approving."
    return None


def _wide_scope(s: AccessSubject) -> str | None:
    if s.scope.databases or s.object_count > WIDE_SCOPE_OBJECTS:
        return "The scope covers whole databases or many objects; prefer schemas or tables."
    return None


ACCESS_RULES: tuple[AccessRule, ...] = (
    AccessRule("ACCESS_WRITE_PRODUCTION", PolicySeverity.blocking,
               "Request read access, or ask a governance admin to allow external writes for production.",
               _write_production),
    AccessRule("ACCESS_MODE_UNSUPPORTED", PolicySeverity.blocking,
               "Request an access mode the connector supports.", _mode_unsupported),
    AccessRule("ACCESS_INTEGRATION_MISSING", PolicySeverity.warning,
               "Ask a tenant admin to set the connector integration.", _integration_missing),
    AccessRule("ACCESS_WRITE_MODE", PolicySeverity.warning, "Confirm that write access is required.", _write_mode),
    AccessRule("ACCESS_WIDE_SCOPE", PolicySeverity.warning, "Narrow the scope to the objects that are needed.",
               _wide_scope),
)


def evaluate_access(subject: AccessSubject) -> list[dict[str, Any]]:
    """One result per rule: passed, or a finding with its severity, message and remediation."""
    results: list[dict[str, Any]] = []
    for rule in ACCESS_RULES:
        message = rule.check(subject)
        results.append({"rule_id": rule.id, "severity": rule.severity.value, "passed": message is None,
                        "message": message or "", "remediation": "" if message is None else rule.remediation})
    return results
