from __future__ import annotations

from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, RequirementInput, RequirementSummary


class RequirementAgent(BaseAgent):
    name = "requirement"
    description = "Normalizes user requirements and identifies gaps."

    def run(self, context: dict) -> AgentResult:
        requirement: RequirementInput = context["requirement"]
        normalized = RequirementInput(
            use_case=requirement.use_case.strip(),
            cloud_provider=requirement.cloud_provider.lower().strip(),
            environment_type=requirement.environment_type.lower().strip(),
            expected_data_volume_gb_per_day=requirement.expected_data_volume_gb_per_day,
            retention_days=requirement.retention_days,
            availability_target=requirement.availability_target,
            budget_preference=requirement.budget_preference,
            compliance_requirements=requirement.compliance_requirements,
            preferred_components=[component.lower() for component in requirement.preferred_components],
        )

        missing_fields = []
        follow_up_questions = []
        checks = {
            "expected_data_volume_gb_per_day": "What is your expected daily data volume (GB/day)?",
            "retention_days": "How many days of data retention are required?",
            "availability_target": "What availability target is required (e.g., 99.9%)?",
            "compliance_requirements": "Are there compliance requirements (SOC2, HIPAA, GDPR)?",
        }
        for field, question in checks.items():
            value = getattr(normalized, field)
            if value is None or value == []:
                missing_fields.append(field)
                follow_up_questions.append(question)

        summary = RequirementSummary(normalized, missing_fields, follow_up_questions)
        return AgentResult(summary, "Requirement normalization complete", {"missing_count": len(missing_fields)})
