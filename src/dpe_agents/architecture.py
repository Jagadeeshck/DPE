from __future__ import annotations

from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, ComponentSelection, PlatformBlueprint, RequirementSummary

_ALLOWED = {"kafka", "rdbms", "elasticsearch", "object_storage", "spark"}


class ArchitectureAgent(BaseAgent):
    name = "architecture"
    permissions = frozenset({"read", "generate"})
    description = "Converts requirements into a deterministic platform blueprint."

    def run(self, context: dict) -> AgentResult:
        summary: RequirementSummary = context["requirement_summary"]
        req = summary.normalized_requirement
        preferred = [c for c in req.preferred_components if c in _ALLOWED]
        if not preferred:
            preferred = ["rdbms", "object_storage"]

        components = [ComponentSelection(name=c, rationale="Preferred component mapping") for c in preferred]
        observability = "grafana" if req.cloud_provider == "aws" else "elasticsearch"
        notes = [
            "Blueprint is proposal-only and must be approved before apply.",
            "Use provider-specific Terraform modules under terraform/<provider>.",
        ]
        risks = []
        if req.expected_data_volume_gb_per_day and req.expected_data_volume_gb_per_day > 500:
            risks.append("High ingestion volume may require partition tuning and autoscaling.")
        if req.retention_days and req.retention_days > 365:
            risks.append("Long retention increases storage cost and compliance obligations.")

        blueprint = PlatformBlueprint(
            cloud_provider=req.cloud_provider,
            environment_type=req.environment_type,
            components=components,
            observability_backend=observability,
            deployment_notes=notes,
            risks=risks,
            requires_approval=req.environment_type == "production",
        )
        return AgentResult(blueprint, "Architecture blueprint generated")
