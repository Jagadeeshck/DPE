"""Tenant-aware policy engine. Default rules keep the legacy ids; tenants may only tighten them.

Tenant policies apply in addition to the platform defaults (requirement 7.4). A tenant override can raise a rule's
severity. It can never disable a default rule or lower its severity: the write is rejected with
``default_policy_not_overridable`` and evaluation ignores such an override anyway. The legacy ``policy.py`` is
untouched and keeps serving the legacy routes.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dpe.tenancy import ActorType, TenantContext
from dpe_api.dependencies import get_repository, get_tenant_state
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_api.policy import PolicySeverity
from dpe_api.tenant_state import TenantState

_RANK = {PolicySeverity.info: 0, PolicySeverity.warning: 1, PolicySeverity.blocking: 2}
_SECRET_MARKERS = ("password", "secret", "token", "key")
_SECRET_REF_KEYS = ("secret_ref", "value_from_env")
_NETWORK_MARKERS = ("vpc", "subnet", "security_group", "network", "sg")


class DefaultPolicyNotOverridable(ValueError):
    """A tenant tried to disable or loosen a platform default rule."""

    code = "default_policy_not_overridable"

    def __init__(self, rule_id: str, message: str) -> None:
        super().__init__(message)
        self.rule_id = rule_id


@dataclass(frozen=True)
class Subject:
    components: list[dict[str, Any]]
    constraints: dict[str, Any]
    environment_type: str
    actor_type: ActorType

    @property
    def is_production(self) -> bool:
        return self.environment_type in {"prod", "production"}


@dataclass(frozen=True)
class Finding:
    message: str
    field: str | None = None
    severity: PolicySeverity | None = None  # None = the rule's severity


@dataclass(frozen=True)
class PolicyRule:
    id: str
    severity: PolicySeverity
    non_overridable: bool
    remediation: str
    check: Callable[[Subject], list[Finding]]


def _walk(value: Any, path: str) -> Iterator[tuple[str, str, Any]]:
    """Yield (path, key, value) for every mapping entry at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            yield here, str(key), item
            yield from _walk(item, here)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, f"{path}[{index}]")


def _placeholder(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.lower()
    return "placeholder" in lowered or lowered in {"tbd", "changeme", "example"}


def _plaintext_secret(subject: Subject) -> list[Finding]:
    found = []
    for path, key, value in _walk({"components": subject.components, "constraints": subject.constraints}, ""):
        lowered = key.lower()
        if lowered in _SECRET_REF_KEYS or lowered.endswith("_ref"):
            continue
        if any(marker in lowered for marker in _SECRET_MARKERS) and isinstance(value, str):
            found.append(Finding(f"Plaintext secret detected at {path}.", path))
    return found


def _prod_observability(subject: Subject) -> list[Finding]:
    if not subject.is_production:
        return []
    observability = subject.constraints.get("observability")
    enabled = isinstance(observability, dict) and bool(observability.get("enabled"))
    if enabled or any(c.get("type") == "observability" for c in subject.components):
        return []
    return [Finding("Production deployments must enable observability.", "constraints.observability.enabled")]


def _placeholder_networking(subject: Subject) -> list[Finding]:
    severity = PolicySeverity.blocking if subject.is_production else PolicySeverity.warning
    found = []
    for path, key, value in _walk({"components": subject.components, "constraints": subject.constraints}, ""):
        if any(marker in key.lower() for marker in _NETWORK_MARKERS) and _placeholder(value):
            found.append(Finding(f"Placeholder networking value detected at {path}.", path, severity))
    return found


def _agent_generated(subject: Subject) -> list[Finding]:
    if subject.actor_type != ActorType.agent:
        return []
    return [Finding("Agent-generated deployments require explicit human approval before apply.", "actor")]


DEFAULT_RULES: tuple[PolicyRule, ...] = (
    PolicyRule("PLAINTEXT_SECRET", PolicySeverity.blocking, True,
               "Use secret_ref or value_from_env secret mapping instead of plaintext.", _plaintext_secret),
    PolicyRule("PROD_OBSERVABILITY_REQUIRED", PolicySeverity.blocking, True,
               "Set observability.enabled to true and configure required telemetry outputs.", _prod_observability),
    PolicyRule("PLACEHOLDER_NETWORKING", PolicySeverity.warning, True,
               "Replace placeholder networking identifiers with real environment-specific IDs.",
               _placeholder_networking),
    PolicyRule("AGENT_APPLY_REQUIRES_HUMAN_APPROVAL", PolicySeverity.warning, True,
               "Approve the associated plan deployment through the approval endpoint before applying.",
               _agent_generated),
)
RULES_BY_ID = {rule.id: rule for rule in DEFAULT_RULES}


def _stronger(a: PolicySeverity, b: PolicySeverity) -> PolicySeverity:
    return a if _RANK[a] >= _RANK[b] else b


def validate_overrides(overrides: dict[str, dict[str, Any]]) -> None:
    """Tenant overrides may only tighten. Raises ValueError (422) otherwise."""
    for rule_id, override in overrides.items():
        rule = RULES_BY_ID.get(rule_id)
        if rule is None:
            raise ValueError(f"unknown policy {rule_id}")
        severity = override.get("severity")
        if severity is not None and _RANK[severity] < _RANK[rule.severity]:
            raise DefaultPolicyNotOverridable(
                rule_id, f"policy {rule_id} cannot be loosened below {rule.severity.value}")
        if override.get("enabled") is False:
            raise DefaultPolicyNotOverridable(rule_id, f"policy {rule_id} cannot be disabled")


def evaluate(subject: Subject, overrides: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return one PolicyResult per finding, plus a passed result for each enabled rule without findings."""
    overrides = overrides or {}
    results: list[dict[str, Any]] = []
    for rule in DEFAULT_RULES:
        override = overrides.get(rule.id, {})
        # Defense in depth: a stored override can only raise the severity. A disable or a downgrade is ignored.
        floor = _stronger(rule.severity, override.get("severity") or rule.severity)
        findings = rule.check(subject)
        if not findings:
            results.append({"rule_id": rule.id, "severity": rule.severity.value, "passed": True,
                            "message": "", "remediation": ""})
        for finding in findings:
            severity = _stronger(finding.severity or rule.severity, floor)
            results.append({"rule_id": rule.id, "severity": severity.value, "passed": False,
                            "message": finding.message, "remediation": rule.remediation, "field": finding.field})
    return results


def first_blocking(results: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((r for r in results if not r["passed"] and r["severity"] == PolicySeverity.blocking.value), None)


# Routes ----------------------------------------------------------------------------------------------------

router = APIRouter(prefix="/v1")


class PolicyInput(BaseModel):
    id: str
    severity: PolicySeverity | None = None
    non_overridable: bool | None = None
    scope: str | None = None
    rule: dict[str, Any] = Field(default_factory=dict)


class EvaluateInput(BaseModel):
    project_id: str | None = None
    environment_id: str
    components: list[dict[str, Any]] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str | None = None


def _policy_view(rule: PolicyRule, override: dict[str, Any] | None) -> dict[str, Any]:
    severity = _stronger(rule.severity, (override or {}).get("severity") or rule.severity)
    return {"id": rule.id, "scope": "tenant" if override else "default", "severity": severity.value,
            "non_overridable": rule.non_overridable,
            "rule": {"enabled": True, "remediation": rule.remediation}}


@router.get("/policies")
def list_policies(ctx: TenantContext = Depends(require(Permission.admin)),
                  state: TenantState = Depends(get_tenant_state)) -> list[dict[str, Any]]:
    overrides = state.get_policies(ctx.tenant_id)
    return [_policy_view(rule, overrides.get(rule.id)) for rule in DEFAULT_RULES]


@router.put("/policies")
def put_policies(payload: list[PolicyInput], ctx: TenantContext = Depends(require(Permission.admin)),
                 state: TenantState = Depends(get_tenant_state), repo=Depends(get_repository)) -> list[dict[str, Any]]:
    overrides: dict[str, dict[str, Any]] = {}
    for item in payload:
        override: dict[str, Any] = {}
        if item.severity is not None:
            override["severity"] = item.severity
        if item.rule.get("enabled") is False:
            override["enabled"] = False
        overrides[item.id] = override
    try:
        validate_overrides(overrides)
    except DefaultPolicyNotOverridable as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "rule_id": exc.rule_id,
                                                     "message": str(exc)}) from None
    state.set_policies(ctx.tenant_id, overrides)
    repo.for_tenant(ctx).audit.append("policy.updated", "policy", ctx.tenant_id, {"rules": sorted(overrides)})
    return [_policy_view(rule, overrides.get(rule.id)) for rule in DEFAULT_RULES]


@router.post("/policies/evaluate")
def evaluate_policies(payload: EvaluateInput, ctx: TenantContext = Depends(require(Permission.read)),
                      state: TenantState = Depends(get_tenant_state), repo=Depends(get_repository)):
    check_body_tenant(ctx, payload.tenant_id)
    env = repo.for_tenant(ctx).environments.get(payload.environment_id)
    if env is None:
        raise not_found()
    subject = Subject(payload.components, payload.constraints, env.type.value, ctx.actor_type)
    return evaluate(subject, state.get_policies(ctx.tenant_id))
