from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


@dataclass
class RequirementInput:
    use_case: str
    cloud_provider: str
    environment_type: str
    expected_data_volume_gb_per_day: int | None = None
    retention_days: int | None = None
    availability_target: str | None = None
    budget_preference: str | None = None
    compliance_requirements: list[str] = field(default_factory=list)
    preferred_components: list[str] = field(default_factory=list)


@dataclass
class RequirementSummary:
    normalized_requirement: RequirementInput
    missing_fields: list[str] = field(default_factory=list)
    follow_up_questions: list[str] = field(default_factory=list)


@dataclass
class ComponentSelection:
    name: str
    enabled: bool = True
    rationale: str = ""


@dataclass
class PlatformBlueprint:
    cloud_provider: str
    environment_type: str
    components: list[ComponentSelection]
    observability_backend: str
    deployment_notes: list[str]
    risks: list[str]
    requires_approval: bool


@dataclass
class SecurityFinding:
    severity: str
    category: str
    message: str
    requires_approval: bool = False


@dataclass
class CostEstimate:
    t_shirt_size: str
    cost_drivers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class GeneratedConfig:
    config: dict[str, Any]
    redacted_config: dict[str, Any]


@dataclass
class ApprovalRequirement:
    required: bool
    reasons: list[str] = field(default_factory=list)


@dataclass
class AgentResult:
    result: Any
    summary: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentAction:
    id: str
    agent_name: str
    action: str
    input_summary: str
    output_summary: str
    created_at: str
    requires_approval: bool
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        agent_name: str,
        action: str,
        input_summary: str,
        output_summary: str,
        requires_approval: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> "AgentAction":
        return cls(
            id=str(uuid4()),
            agent_name=agent_name,
            action=action,
            input_summary=input_summary,
            output_summary=output_summary,
            created_at=datetime.now(timezone.utc).isoformat(),
            requires_approval=requires_approval,
            metadata=metadata or {},
        )


@dataclass
class AgentWorkflowResult:
    requirement_summary: RequirementSummary
    blueprint: PlatformBlueprint
    security_findings: list[SecurityFinding]
    cost_estimate: CostEstimate
    generated_config: dict[str, Any]
    validation_result: dict[str, Any]
    approval_requirement: ApprovalRequirement
    audit_actions: list[AgentAction]
