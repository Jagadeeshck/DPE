"""Tenant-bound storage for agent tasks.
repository.md 1.1.0 has no agent task table, so the store lives here behind ``AgentTaskStore``.
Needed repository addition (WS2): ``TenantRepository.agent_tasks`` with ``create/get/update/list`` and a migration
with ``tenant_id`` and row-level security. ``InMemoryAgentTaskStore`` is then replaced by the repository one.
"""

from __future__ import annotations
import threading
from typing import Protocol
from dpe.tenancy import TenantContext
from dpe_agents.contract import AgentTask


class TenantAgentTasks(Protocol):
    def save(self, task: AgentTask) -> AgentTask: ...
    def get(self, task_id: str) -> AgentTask | None: ...
    def list(self, agent_type: str | None = None) -> list[AgentTask]: ...


class AgentTaskStore(Protocol):
    def for_tenant(self, ctx: TenantContext) -> TenantAgentTasks: ...


class _TenantView:
    def __init__(self, rows: dict[str, AgentTask], lock: threading.RLock, tenant_id: str) -> None:
        self._rows, self._lock, self._tenant_id = rows, lock, tenant_id

    def save(self, task: AgentTask) -> AgentTask:
        if task.tenant_id != self._tenant_id:
            raise ValueError("task tenant does not match context")
        with self._lock:
            self._rows[task.id] = task.model_copy(deep=True)
        return task

    def get(self, task_id: str) -> AgentTask | None:
        with self._lock:
            row = self._rows.get(task_id)
        return row.model_copy(deep=True) if row is not None and row.tenant_id == self._tenant_id else None

    def list(self, agent_type: str | None = None) -> list[AgentTask]:
        with self._lock:
            rows = [r for r in self._rows.values() if r.tenant_id == self._tenant_id]
        rows = [r for r in rows if agent_type is None or r.agent_type == agent_type]
        return sorted((r.model_copy(deep=True) for r in rows), key=lambda r: (r.created_at, r.id))


class InMemoryAgentTaskStore:
    def __init__(self) -> None:
        self._rows: dict[str, AgentTask] = {}
        self._lock = threading.RLock()

    def for_tenant(self, ctx: TenantContext) -> _TenantView:
        return _TenantView(self._rows, self._lock, ctx.tenant_id)
