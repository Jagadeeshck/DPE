from __future__ import annotations

from dpe_agents.models import AgentAction


class AgentAuditLog:
    def __init__(self) -> None:
        self._actions: list[AgentAction] = []

    def append(self, action: AgentAction) -> None:
        self._actions.append(action)

    def list_actions(self) -> list[AgentAction]:
        return list(self._actions)
