"""Agent protocol types (docs/contracts/agent-protocol.md 1.0.0)."""

from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Literal, Protocol
from uuid import uuid4
from pydantic import BaseModel, Field
from dpe.tenancy import TenantContext

ALLOWED_AGENT_PERMISSIONS = frozenset({"read", "generate", "validate"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ToolSpec(BaseModel):
    name: str
    description: str = ""


class Evidence(BaseModel):
    """Reference to observability data read through the ObservabilityGateway by the caller."""

    source: str
    time: str
    metric: str
    value: str = ""


class AgentTask(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    tenant_id: str
    agent_type: str
    input: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "succeeded", "failed"] = "pending"
    output: dict[str, Any] | None = None
    fallback: bool = False
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    completed_at: datetime | None = None


class AgentResult(BaseModel):
    """Result of a contract-level agent call. ``fallback`` is true when the deterministic path answered."""

    output: dict[str, Any]
    fallback: bool = False


class RemediationAction(BaseModel):
    id: str
    incident_id: str
    summary: str
    blueprint_diff: dict[str, Any]
    impact: str
    risk: Literal["low", "medium", "high"]


class Agent(Protocol):
    agent_type: str
    permissions: frozenset[str]

    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult: ...


class LLMProvider(Protocol):
    def complete(self, prompt: str, tools: list[ToolSpec] | None = None) -> str: ...
