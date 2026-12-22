# Agent Protocol

- **Version:** 1.1.0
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

class RedactingLLMProvider:   # wraps an LLMProvider; Redactor is dpe.secrets.Redactor, the only redactor
    def __init__(self, inner: LLMProvider, fallback: Callable[..., str], redactor: Redactor, timeout: float): ...
    def complete_with_status(self, prompt, tools=None) -> tuple[str, bool]: ...   # (text, fallback); no last_fallback
    def complete(self, prompt, tools=None) -> str: ...
class AgentService:
    def __init__(self, registry: AgentRegistry, repository: Repository, redactor: Redactor | None = None): ...
    def run(self, agent_type: str, task_input: dict, ctx: TenantContext, secrets: Iterable[SecretValue] = ()) -> AgentTask: ...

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
4. `RedactingLLMProvider` redacts inputs and outputs. On error or timeout it falls back to the deterministic implementation and returns `fallback=true`. If the fallback raises, it returns `("", True)`. The flag is returned per call and never stored on the provider, so concurrent calls are independent. On timeout the future is cancelled where possible; a call already running in its thread cannot be interrupted, and its late result is discarded.
5. Agent tasks persist through `TenantRepository.agent_tasks` (repository.md 1.2.0), created before the agent runs. Every invocation appends an `AuditEvent` (`actor_type="agent"`) through the repository and records a `Usage` entry for quota accounting.
6. Agent output carries evidence references (gateway source, time, metric) for each claimed cause.
7. Agents never receive secret values. Only `SecretRef` or redacted summaries. Redaction uses the shared `dpe.secrets.Redactor` (`scrub` and `scrub_text`): secret-shaped text (key=value pairs, bearer tokens, cloud access key ids, private key blocks) is masked without any registration. Free-text secrets with no recognizable shape are masked only when the job passes the resolved `SecretValue`s in `AgentService.run(..., secrets=...)`; they apply to that call only and the service redactor retains nothing.
8. Agent runs are deterministic for the deterministic path given equal input.

## Change rules

See `README.md` common rules. Additionally:

- A new agent type is minor.
- Expanding `ALLOWED_AGENT_PERMISSIONS` is major and needs security review.
- Changing `AgentResult` or `RemediationAction` fields is coordinated with `rest-api-v1.yaml`.

## Change log

- 1.0.0: initial version.
- 1.1.0: tasks persist through `TenantRepository.agent_tasks`; one shared `Redactor` in `dpe.secrets`; `AgentService.run(..., secrets)`; `AgentService` takes the repository instead of a task store; `RedactingLLMProvider.last_fallback` removed (use `complete_with_status`).
