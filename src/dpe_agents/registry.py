"""Agent registry: refuses any agent that declares a permission outside read, generate, validate."""

from __future__ import annotations
from typing import Any
from dpe_agents.contract import ALLOWED_AGENT_PERMISSIONS


class PermissionNotAllowedError(ValueError):
    """Raised when an agent declares a permission beyond the allowlist."""


class AgentRegistry:
    def __init__(self) -> None:
        self._agents: dict[str, Any] = {}

    def register(self, agent: Any) -> None:
        agent_type = getattr(agent, "agent_type", None)
        permissions = getattr(agent, "permissions", None)
        if not agent_type or permissions is None:
            raise PermissionNotAllowedError("agent must declare agent_type and permissions")
        extra = frozenset(permissions) - ALLOWED_AGENT_PERMISSIONS
        if extra:
            raise PermissionNotAllowedError(f"agent {agent_type} declares forbidden permissions: {sorted(extra)}")
        if agent_type in self._agents:
            raise ValueError(f"agent {agent_type} already registered")
        self._agents[agent_type] = agent

    def get(self, agent_type: str) -> Any | None:
        return self._agents.get(agent_type)

    def types(self) -> list[str]:
        return sorted(self._agents)
