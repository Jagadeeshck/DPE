from __future__ import annotations

from dpe_agents.architecture import ArchitectureAgent
from dpe_agents.audit import AgentAuditLog
from dpe_agents.cost import CostAgent
from dpe_agents.iac import IaCAgent
from dpe_agents.models import AgentAction, AgentWorkflowResult, ApprovalRequirement, RequirementInput
from dpe_agents.requirement import RequirementAgent
from dpe_agents.security import SecurityAgent
from dpe_agents.validation import ValidationAgent


class AgentOrchestrator:
    def __init__(self) -> None:
        self.audit_log = AgentAuditLog()
        self.requirement_agent = RequirementAgent()
        self.architecture_agent = ArchitectureAgent()
        self.security_agent = SecurityAgent()
        self.cost_agent = CostAgent()
        self.iac_agent = IaCAgent()
        self.validation_agent = ValidationAgent()

    def _record(
        self, agent_name: str, action: str, input_summary: str, output_summary: str, requires_approval: bool = False
    ) -> None:
        self.audit_log.append(
            AgentAction.build(agent_name, action, input_summary, output_summary, requires_approval=requires_approval)
        )

    def run_design_workflow(self, requirement: RequirementInput) -> AgentWorkflowResult:
        req_res = self.requirement_agent.run({"requirement": requirement})
        self._record("requirement", "normalize", "raw requirement input", req_res.summary)

        arch_res = self.architecture_agent.run({"requirement_summary": req_res.result})
        self._record(
            "architecture", "blueprint", "normalized requirement", arch_res.summary, arch_res.result.requires_approval
        )

        sec_res = self.security_agent.run({"requirement_summary": req_res.result, "blueprint": arch_res.result})
        self._record("security", "review", "blueprint + requirements", sec_res.summary)

        cost_res = self.cost_agent.run({"requirement_summary": req_res.result, "blueprint": arch_res.result})
        self._record("cost", "estimate", "blueprint", cost_res.summary)

        iac_res = self.iac_agent.run({"blueprint": arch_res.result})
        self._record("iac", "generate_config", "blueprint", iac_res.summary)

        val_res = self.validation_agent.run({"generated_config": iac_res.result})
        self._record("validation", "validate_config", "generated config", val_res.summary)

        approval_reasons = [f.message for f in sec_res.result if f.requires_approval]
        if (
            arch_res.result.requires_approval
            and "Production workflow requires explicit approval." not in approval_reasons
        ):
            approval_reasons.append("Production workflow requires explicit approval.")

        return AgentWorkflowResult(
            requirement_summary=req_res.result,
            blueprint=arch_res.result,
            security_findings=sec_res.result,
            cost_estimate=cost_res.result,
            generated_config=iac_res.result.redacted_config,
            validation_result=val_res.result,
            approval_requirement=ApprovalRequirement(required=bool(approval_reasons), reasons=approval_reasons),
            audit_actions=self.audit_log.list_actions(),
        )
