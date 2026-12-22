from __future__ import annotations

from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, PlatformBlueprint, RequirementSummary, SecurityFinding


class SecurityAgent(BaseAgent):
    name = "security"
    description = "Reviews security and compliance assumptions."

    def run(self, context: dict) -> AgentResult:
        blueprint: PlatformBlueprint = context["blueprint"]
        summary: RequirementSummary = context["requirement_summary"]
        findings: list[SecurityFinding] = []

        if not summary.normalized_requirement.compliance_requirements:
            findings.append(SecurityFinding("medium", "compliance", "Compliance requirements are missing."))
        if blueprint.environment_type == "production":
            findings.append(
                SecurityFinding("high", "approval", "Production workflow requires explicit approval.", True)
            )
        if not blueprint.observability_backend:
            findings.append(SecurityFinding("high", "observability", "Missing observability backend."))
        findings.append(
            SecurityFinding("low", "secrets", "Secret values must be passed by secret_ref/value_from_env only.")
        )
        findings.append(
            SecurityFinding(
                "medium", "network", "Assuming private networking; avoid public network exposure by default."
            )
        )
        return AgentResult(findings, "Security review completed", {"findings": len(findings)})
