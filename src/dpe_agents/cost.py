from __future__ import annotations

from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, CostEstimate, PlatformBlueprint, RequirementSummary


class CostAgent(BaseAgent):
    name = "cost"
    description = "Produces deterministic rough cost estimate."

    def run(self, context: dict) -> AgentResult:
        blueprint: PlatformBlueprint = context["blueprint"]
        summary: RequirementSummary = context["requirement_summary"]

        drivers = [c.name for c in blueprint.components if c.name in {"kafka", "spark", "elasticsearch"}]
        if summary.normalized_requirement.retention_days and summary.normalized_requirement.retention_days > 180:
            drivers.append("retention")
        if summary.normalized_requirement.availability_target and "99.9" in summary.normalized_requirement.availability_target:
            drivers.append("high availability")

        size = "low"
        if len(drivers) >= 2:
            size = "medium"
        if len(drivers) >= 4:
            size = "high"

        estimate = CostEstimate(t_shirt_size=size, cost_drivers=drivers, notes=["Estimate is directional only."])
        return AgentResult(estimate, "Cost estimate generated")
