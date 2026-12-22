from __future__ import annotations

from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult


class OpsAgent(BaseAgent):
    name = "ops"
    description = "Provides deterministic remediation advice for failed deployments."

    def run(self, context: dict) -> AgentResult:
        logs = (context.get("logs") or "").lower()
        error = (context.get("error") or "").lower()
        suggestions = []
        if "accessdenied" in logs or "permission" in error:
            suggestions.append(
                "Verify IAM/RBAC permissions for Terraform and configuration management execution roles."
            )
        if "timeout" in logs:
            suggestions.append(
                "Review network reachability, security groups, and service quotas; then retry plan/apply."
            )
        if "invalid" in error or "validation" in logs:
            suggestions.append("Run configuration validation and fix schema/secret reference issues before deployment.")
        if not suggestions:
            suggestions.append(
                "Collect Terraform plan output and agent audit events, then triage by failing component."
            )
        step = str(context.get("failing_step") or "").strip()
        if step:  # requirement 10.7: every suggestion names the failing step
            suggestions = [f"[step: {step}] {text}" for text in suggestions]
        return AgentResult({"suggestions": suggestions}, "Ops remediation suggestions generated")
