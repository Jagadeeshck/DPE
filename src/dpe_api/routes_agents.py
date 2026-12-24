"""``POST /v1/agents/workflow`` and ``POST /v1/agents/{type}``. Agents read, generate and validate only: nothing here
creates a run, a job or an approval, and nothing calls apply."""
from __future__ import annotations
import dataclasses
from typing import Any, Callable
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, ValidationError
from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_agents.architecture import ArchitectureAgent
from dpe_agents.contract import AgentResult, AgentTask
from dpe_agents.cost import CostAgent
from dpe_agents.iac import IaCAgent
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.models import RequirementInput
from dpe_agents.ops import OpsAgent
from dpe_agents.orchestrator import AgentOrchestrator
from dpe_agents.registry import AgentRegistry
from dpe_agents.remediation import RemediationAgent
from dpe_agents.requirement import RequirementAgent
from dpe_agents.security import SecurityAgent
from dpe_agents.service import AgentService, LegacyAgentAdapter, UnknownAgentError
from dpe_agents.validation import ValidationAgent
from dpe_api.dependencies import get_redactor, get_repository
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_api.quotas import check_quota
from dpe_store import StoreError
router = APIRouter(prefix="/v1")
WORKFLOW_TYPE = "workflow"
class RequirementBody(BaseModel):
    """The design agents take a requirement. Unknown keys are rejected with 422."""
    model_config = ConfigDict(extra="forbid")
    use_case: str
    cloud_provider: str
    environment_type: str
    expected_data_volume_gb_per_day: int | None = None
    retention_days: int | None = None
    availability_target: str | None = None
    budget_preference: str | None = None
    compliance_requirements: list[str] = []
    preferred_components: list[str] = []
def _requirement(task_input: dict[str, Any]) -> RequirementInput:
    return RequirementInput(**RequirementBody(**task_input).model_dump())
def _design_context(name: str, task_input: dict[str, Any]) -> dict[str, Any]:
    """Build the context a deterministic design agent expects from a requirement, running its upstream agents."""
    requirement = _requirement(task_input)
    if name == "requirement":
        return {"requirement": requirement}
    summary = RequirementAgent().run({"requirement": requirement}).result
    if name == "architecture":
        return {"requirement_summary": summary}
    blueprint = ArchitectureAgent().run({"requirement_summary": summary}).result
    if name in ("security", "cost"):
        return {"requirement_summary": summary, "blueprint": blueprint}
    if name == "iac":
        return {"blueprint": blueprint}
    return {"generated_config": IaCAgent().run({"blueprint": blueprint}).result}  # validation
class _ContextAgent:
    """Lets a ``BaseAgent`` take the JSON task input: converts it to the agent's context first."""
    def __init__(self, agent: Any, build: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.agent, self.build = agent, build
        self.agent_type = agent.agent_type
        self.permissions = frozenset(agent.permissions)
    def run(self, context: dict[str, Any]) -> Any:
        return self.agent.run(self.build(context))
class WorkflowAgent:
    """The deterministic design workflow as one agent call, so quota, usage and audit apply to it."""
    agent_type = WORKFLOW_TYPE
    permissions = frozenset({"read", "generate", "validate"})
    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult:
        result = AgentOrchestrator().run_design_workflow(_requirement(task.input))
        return AgentResult(output=dataclasses.asdict(result), fallback=True)
def get_full_agent_service(repo: Any = Depends(get_repository),
                           redactor: Redactor = Depends(get_redactor)) -> AgentService:
    registry = AgentRegistry()
    registry.register(IncidentAnalysisAgent())
    registry.register(RemediationAgent())
    for agent in (RequirementAgent(), ArchitectureAgent(), SecurityAgent(), CostAgent(), IaCAgent(),
                  ValidationAgent()):
        registry.register(LegacyAgentAdapter(_ContextAgent(agent, lambda i, n=agent.agent_type: _design_context(n, i))))
    registry.register(LegacyAgentAdapter(_ContextAgent(OpsAgent(), lambda i: i)))
    registry.register(WorkflowAgent())
    return AgentService(registry, repo, redactor)
def _run(service: AgentService, repo: Any, agent_type: str, body: dict[str, Any], ctx: TenantContext,
         redactor: Redactor) -> dict[str, Any]:
    body = dict(body)
    check_body_tenant(ctx, body.pop("tenant_id", None))
    if service.registry.get(agent_type) is None:
        raise not_found()
    if agent_type in (WORKFLOW_TYPE, "requirement", "architecture", "security", "cost", "iac", "validation"):
        try:
            _requirement(body)
        except ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail=redactor.scrub(exc.errors(include_input=False, include_url=False))) from None
    check_quota(repo.for_tenant(ctx), "agent_calls")
    try:
        task = service.run(agent_type, body, ctx)
    except UnknownAgentError:
        raise not_found() from None
    except StoreError:
        raise  # suspended tenant, quota: handled by the app
    except Exception as exc:  # noqa: BLE001 - the task is stored as failed; the caller gets a redacted message
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail={
            "code": "agent_failed", "message": redactor.scrub_text(f"{type(exc).__name__}: {exc}")}) from None
    return {"output": task.output or {}, "fallback": task.fallback, "task_id": task.id}
@router.post("/agents/workflow")
def run_workflow(body: dict[str, Any], ctx: TenantContext = Depends(require(Permission.write)),
                 repo=Depends(get_repository), service: AgentService = Depends(get_full_agent_service),
                 redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    return _run(service, repo, WORKFLOW_TYPE, body, ctx, redactor)
@router.post("/agents/{type}")
def run_agent(type: str, body: dict[str, Any], ctx: TenantContext = Depends(require(Permission.write)),
              repo=Depends(get_repository), service: AgentService = Depends(get_full_agent_service),
              redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    return _run(service, repo, type, body, ctx, redactor)
