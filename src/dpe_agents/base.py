from __future__ import annotations
from dpe_agents.models import AgentResult


class BaseAgent:
    name: str = "base"
    description: str = "Base deterministic agent"
    # Least privilege by default: read only. Agents that generate or validate override this.
    permissions: frozenset[str] = frozenset({"read"})

    @property
    def agent_type(self) -> str:
        return self.name

    def run(self, context: dict) -> AgentResult:
        raise NotImplementedError
