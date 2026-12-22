"""AgentService: runs registered agents, persists tasks and audits every call through the repository."""

from __future__ import annotations
import dataclasses
from datetime import datetime, timezone
from typing import Any, Iterable
from dpe.secrets import Redactor, SecretValue
from dpe.tenancy import ActorType, TenantContext
from dpe_agents.contract import AgentResult, AgentTask
from dpe_agents.llm import bound_secrets
from dpe_agents.registry import AgentRegistry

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


def _as_task(record: Any) -> AgentTask:
    return AgentTask(**record.model_dump())


class AgentService:
    """Runs registered agents. ``run`` never changes the shared ``redactor``; each call works on a fork of it."""

    def __init__(self, registry: AgentRegistry, repository: Any, redactor: Redactor | None = None) -> None:
        self.registry = registry
        self.repository = repository
        self.redactor = redactor or Redactor()

    def run(
        self,
        agent_type: str,
        task_input: dict[str, Any],
        ctx: TenantContext,
        secrets: Iterable[SecretValue | str] = (),
    ) -> AgentTask:
        """Run one agent call. ``secrets`` are the resolved values of this job, masked everywhere for this call only."""
        agent = self.registry.get(agent_type)
        if agent is None:
            raise UnknownAgentError(agent_type)
        secrets = tuple(secrets)
        # Audit events carry actor_type=agent and the requesting user's id.
        agent_ctx = dataclasses.replace(ctx, actor_type=ActorType.agent)
        repo = self.repository.for_tenant(agent_ctx)
        redactor = self.redactor.fork(secrets)
        # Create first: a suspended tenant is refused here, before usage is metered or the agent runs.
        # Agents only see redacted input, and so does the stored task.
        record = repo.agent_tasks.create(agent_type, redactor.scrub(task_input))
        task = _as_task(record)
        repo.usage.record(USAGE_KIND, 1, record.id)
        repo.audit.append("agent.run.started", "agent_task", record.id, {"agent_type": agent_type})
        try:
            with bound_secrets(secrets):
                result = agent.run(task, ctx)
        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
            repo.agent_tasks.update(
                record.id, status="failed", error=redactor.scrub_text(f"{type(exc).__name__}: {exc}"),
                completed_at=datetime.now(timezone.utc),
            )
            repo.audit.append("agent.run.failed", "agent_task", record.id, {"agent_type": agent_type})
            raise
        updated = repo.agent_tasks.update(
            record.id, status="succeeded", fallback=result.fallback, output=redactor.scrub(result.output),
            completed_at=datetime.now(timezone.utc),
        )
        repo.audit.append(
            "agent.run.completed", "agent_task", record.id, {"agent_type": agent_type, "fallback": result.fallback}
        )
        return _as_task(updated)
