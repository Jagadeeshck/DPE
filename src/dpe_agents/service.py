"""AgentService: runs registered agents, persists tasks and audits every call through the repository."""

from __future__ import annotations
import dataclasses
from datetime import datetime, timezone
from typing import Any
from dpe.tenancy import ActorType, TenantContext
from dpe_agents.contract import AgentResult, AgentTask
from dpe_agents.llm import Redactor
from dpe_agents.registry import AgentRegistry
from dpe_agents.tasks import AgentTaskStore

USAGE_KIND = "agent_call"


class UnknownAgentError(KeyError):
    """Raised when no agent is registered under the requested type."""


class LegacyAgentAdapter:
    """Exposes a deterministic ``BaseAgent`` (context dict in, dataclass result out) through the Agent protocol."""

    def __init__(self, agent: Any) -> None:
        self.agent = agent
        self.agent_type = agent.agent_type
        self.permissions = frozenset(agent.permissions)

    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult:
        res = self.agent.run(task.input)
        payload = res.result
        if hasattr(payload, "redacted_config"):
            payload = payload.redacted_config
        if dataclasses.is_dataclass(payload) and not isinstance(payload, type):
            payload = dataclasses.asdict(payload)
        elif isinstance(payload, list):
            payload = [dataclasses.asdict(p) if dataclasses.is_dataclass(p) else p for p in payload]
        return AgentResult(output={"summary": res.summary, "result": payload}, fallback=True)


class AgentService:
    def __init__(
        self, registry: AgentRegistry, repository: Any, tasks: AgentTaskStore, redactor: Redactor | None = None
    ) -> None:
        self.registry = registry
        self.repository = repository
        self.tasks = tasks
        self.redactor = redactor or Redactor()

    def run(self, agent_type: str, task_input: dict[str, Any], ctx: TenantContext) -> AgentTask:
        agent = self.registry.get(agent_type)
        if agent is None:
            raise UnknownAgentError(agent_type)
        # Audit events carry actor_type=agent and the requesting user's id.
        agent_ctx = dataclasses.replace(ctx, actor_type=ActorType.agent)
        repo = self.repository.for_tenant(agent_ctx)
        store = self.tasks.for_tenant(ctx)
        # Agents only see redacted input, and so does the stored task.
        task = AgentTask(tenant_id=ctx.tenant_id, agent_type=agent_type, input=self.redactor.redact(task_input))
        # Usage first: a suspended tenant is refused here, before the agent runs.
        repo.usage.record(USAGE_KIND, 1, task.id)
        store.save(task)
        repo.audit.append("agent.run.started", "agent_task", task.id, {"agent_type": agent_type})
        try:
            result = agent.run(task, ctx)
        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
            task.status, task.error = "failed", self.redactor.redact_text(f"{type(exc).__name__}: {exc}")
            task.completed_at = datetime.now(timezone.utc)
            store.save(task)
            repo.audit.append("agent.run.failed", "agent_task", task.id, {"agent_type": agent_type})
            raise
        task.status, task.fallback = "succeeded", result.fallback
        task.output = self.redactor.redact(result.output)
        task.completed_at = datetime.now(timezone.utc)
        store.save(task)
        repo.audit.append(
            "agent.run.completed", "agent_task", task.id, {"agent_type": agent_type, "fallback": result.fallback}
        )
        return task
