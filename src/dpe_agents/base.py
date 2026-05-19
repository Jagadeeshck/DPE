from __future__ import annotations

from dpe_agents.models import AgentResult


class BaseAgent:
    name: str = "base"
    description: str = "Base deterministic agent"

    def run(self, context: dict) -> AgentResult:
        raise NotImplementedError
