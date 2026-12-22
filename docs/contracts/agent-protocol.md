# Agent Protocol

- **Version:** 1.0.0
- **Producer:** WS8 (`src/dpe_agents/`)
- **Consumers:** WS1 (agent routes, workflow), WS7 (Night_Shift calls `IncidentAnalysisAgent`)
- **Requirements:** 12, 15, 16.7

## Interface

```python
ALLOWED_AGENT_PERMISSIONS = frozenset({"read", "generate", "validate"})

class Agent(Protocol):
    agent_type: str
    permissions: frozenset[str]
    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult: ...

class LLMProvider(Protocol):
    def complete(self, prompt: str, tools: list[ToolSpec] | None = None) -> str: ...

class RedactingLLMProvider:   # wraps an LLMProvider
    def __init__(self, inner: LLMProvider, fallback: Callable[..., str], redactor: Redactor, timeout: float): ...

class RemediationAction(BaseModel):
    id: str; incident_id: str; summary: str
    blueprint_diff: dict; impact: str; risk: Literal["low", "medium", "high"]

class AgentResult(BaseModel):
    output: dict
    fallback: bool          # true when the deterministic path answered
```

Agents: the seven existing deterministic agents, plus `IncidentAnalysisAgent` and `RemediationAgent`.

## Invariants

1. An agent's `permissions` is a subset of `{read, generate, validate}`. The registry refuses to register any agent declaring another permission.
2. No agent can trigger apply, destroy, approve, revoke or any write against a tenant platform. The API exposes no route that lets an agent do so. Remediation is a proposal (`RemediationAction`) that enters the normal plan, policy, approval, apply flow.
3. Agents read observability data only through `ObservabilityGateway` with the caller's `TenantContext`.
4. `RedactingLLMProvider` redacts inputs and outputs. On error or timeout it falls back to the deterministic implementation and sets `fallback=true`.
5. Every invocation appends an `AuditEvent` (`actor_type="agent"`) through the repository and records a `Usage` entry for quota accounting.
6. Agent output carries evidence references (gateway source, time, metric) for each claimed cause.
7. Agents never receive secret values. Only `SecretRef` or redacted summaries.
8. Agent runs are deterministic for the deterministic path given equal input.

## Change rules

See `README.md` common rules. Additionally:

- A new agent type is minor.
- Expanding `ALLOWED_AGENT_PERMISSIONS` is major and needs security review.
- Changing `AgentResult` or `RemediationAction` fields is coordinated with `rest-api-v1.yaml`.

## Change log

- 1.0.0: initial version.
