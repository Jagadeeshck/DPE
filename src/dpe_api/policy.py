from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel


class PolicySeverity(str, Enum):
    info = "info"
    warning = "warning"
    blocking = "blocking"


class PolicyFinding(BaseModel):
    code: str
    severity: PolicySeverity
    message: str
    remediation: str
    field: str | None = None


class PolicyEvaluationResult(BaseModel):
    allowed: bool
    findings: list[PolicyFinding]


def _contains_placeholder(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.lower()
    return "placeholder" in lowered or lowered in {"tbd", "changeme", "example"}


def evaluate_deployment_policy(config: dict[str, Any], action: str = "plan") -> PolicyEvaluationResult:
    findings: list[PolicyFinding] = []
    env_type = str(config.get("environment_type", "")).lower()
    provider = str(config.get("cloud_provider", "")).lower()
    is_prod = env_type in {"prod", "production"}

    for platform, values in config.get("data_platforms", {}).items():
        if isinstance(values, dict):
            for key, secret in values.items():
                if any(marker in key.lower() for marker in ("password", "secret", "token", "key")):
                    if isinstance(secret, str):
                        findings.append(PolicyFinding(code="PLAINTEXT_SECRET", severity=PolicySeverity.blocking, message=f"Plaintext secret detected for {platform}.{key}.", remediation="Use secret_ref or value_from_env secret mapping instead of plaintext.", field=f"data_platforms.{platform}.{key}"))

    if is_prod:
        observability = config.get("observability")
        enabled = isinstance(observability, dict) and bool(observability.get("enabled"))
        if not enabled:
            findings.append(PolicyFinding(code="PROD_OBSERVABILITY_REQUIRED", severity=PolicySeverity.blocking, message="Production deployments must enable observability.", remediation="Set observability.enabled to true and configure required telemetry outputs.", field="observability.enabled"))

    provider_cfg = config.get(provider, {}) if provider else {}
    if isinstance(provider_cfg, dict):
        for key, value in provider_cfg.items():
            if any(n in key.lower() for n in ("vpc", "subnet", "security_group", "network", "sg")) and _contains_placeholder(value):
                sev = PolicySeverity.blocking if is_prod else PolicySeverity.warning
                findings.append(PolicyFinding(code="PLACEHOLDER_NETWORKING", severity=sev, message=f"Placeholder networking value detected in {provider}.{key}.", remediation="Replace placeholder networking identifiers with real environment-specific IDs.", field=f"{provider}.{key}"))

    generated_by = config.get("generated_by")
    metadata = config.get("metadata") if isinstance(config.get("metadata"), dict) else {}
    if generated_by == "agent" or metadata.get("generated_by") == "agent":
        severity = PolicySeverity.blocking if action == "apply" else PolicySeverity.warning
        findings.append(PolicyFinding(code="AGENT_APPLY_REQUIRES_HUMAN_APPROVAL", severity=severity, message="Agent-generated deployments require explicit human approval before apply.", remediation="Approve the associated plan deployment through the approval endpoint before applying.", field="metadata.generated_by"))

    if action == "apply":
        findings.append(PolicyFinding(code="APPLY_REQUIRES_APPROVAL_GATE", severity=PolicySeverity.info, message="Apply is subject to the approval gate.", remediation="Ensure referenced plan deployment is approved before apply execution."))

    allowed = not any(f.severity == PolicySeverity.blocking for f in findings)
    return PolicyEvaluationResult(allowed=allowed, findings=findings)
