# Design Document

## Overview

DPE evolves from a single-user MVP into a multi-tenant product that is the one console for building, monitoring, analyzing and fixing data platforms. This design extends the existing code: `src/dpe` (deploy engine), `src/dpe_api` (FastAPI control plane), `src/dpe_agents` (deterministic agents), `frontend/` (React wizard) and `terraform/{aws,gcp,azure}`.

Implementation language is Python 3.10+ for backend, workers and agents, TypeScript/React for the frontend, and HCL for Terraform. Property tests use Hypothesis.

### Key decisions

| Decision | Choice | Reason |
|---|---|---|
| Tenancy model | Shared control plane, `tenant_id` on every row, enforced in a repository layer and by PostgreSQL row-level security | Cheapest to operate, strong enough with a defense-in-depth second layer |
| Persistence | PostgreSQL with Alembic migrations, replacing `InMemoryStore` behind the same repository interface | Existing tests keep working through an in-memory repository implementation |
| Job execution | Database-backed job queue, worker processes claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED`; each job runs in an isolated subprocess or container | No new infrastructure required at the start; queue can be swapped later |
| Tenant accounts | Each Environment binds to one customer-supplied Tenant_Account. DPE never creates accounts | Matches how large organizations already manage their landing zones |
| Terraform state | Pluggable `StateBackend` strategy. Default is state and locks stored in the tenant's own account, accessed by role assumption. A tenant's existing Terraform workspace can be used instead. See "State backend options" | Keeps state (which can hold secrets) under the tenant's control |
| Governance | Per-environment `GovernanceProfile`, `ChangeRequest` records, promotion path, change windows, freezes, N-of-M approvals, break-glass, evidence bundles, drift detection | Gives large organizations a controlled route to live |
| Provider model | `ProviderAdapter` protocol plus registry and a conformance suite; Terraform modules per component per provider | New clouds and VMware become registration plus modules |
| Observability | DataObs runs multi-tenant. DPE accesses it only through an Observability Gateway in the control plane. UI renders DataObs data natively in the DPE console | One console, one tenant context, no cross-tenant queries from the browser |
| Agents | Keep deterministic core; add an LLM provider abstraction with redaction and fallback. Agents have read, generate and validate permissions only | Preserves the current safety boundary |
| External platforms | `Connector` contract and registry, signed plugins, request, approve, grant, review, revoke lifecycle. Snowflake first | Lets tenants use platforms they already own through the same governed console |
| Elasticsearch | DataObs requires Elasticsearch and Kibana 9.6 or later | Baseline for alerting, ML, SLO and Cases features used in SRE operations |
| Licensing and branding | Proprietary license owned by KJC InfoTech Limited, one branding asset location, design system with light and dark themes | Matches DataObs and gives a consistent, premium look |
| Parallel delivery | 11 workstreams, each with a Coding Agent definition, owned paths, and versioned contracts in `docs/contracts/` | Allows concurrent work with low merge conflict risk |

### Current state analysis

| Area | Present | Gap |
|---|---|---|
| Control plane | Projects, blueprint validation, policy evaluation, audit events, plan/approve/apply, token auth with 4 roles | In-memory store, no tenants, no OIDC, one `Project` level only, no Environment/Workspace |
| Worker | `jobs.py` in-process job execution | No isolation, no queue, no retry or cancel |
| Terraform | AWS and GCP modules, Azure partial, no networking on Azure | No provider contract, no tenant tags, no VMware |
| Observability | OTel collector Ansible role, backend VM per cloud | Not DataObs, not tenant-aware, not in UI |
| Agents | 7 deterministic agents, audit in memory | No persistence, no LLM abstraction, no incident agents |
| Frontend | Wizard (project, cloud, components, requirements, validation, deployment) | No auth, tenant admin, monitoring, incidents |
| Kiro assets | None (`.kiro/` absent) | Steering, skills, hooks, agents |

## Architecture

```mermaid
flowchart LR
    U[Tenant user] --> FE[DPE Console<br/>Build / Monitor / Analyze / Fix]
    FE --> API[Control Plane API<br/>authn, RBAC, tenant context]
    API --> REPO[(PostgreSQL<br/>RLS by tenant_id)]
    API --> Q[Job queue table]
    API --> OG[Observability Gateway]
    API --> AG[Agent Layer<br/>+ LLM abstraction]
    Q --> W[Workers<br/>isolated job runner]
    W --> REG[Provider Registry]
    REG --> AWS[AWS adapter]
    REG --> GCP[GCP adapter]
    REG --> AZ[Azure adapter]
    REG --> VM[VMware adapter - later]
    W --> SM[Secret managers]
    AWS & GCP & AZ & VM --> RES[Tenant platform resources]
    RES -- OTel --> COL[Collector]
    COL --> DO[DataObs<br/>multi-tenant Elasticsearch]
    OG --> DO
    API -- run traces --> DO
    DO -- incidents --> API
```

### State backend options (for review)

Each tenant runs in its own cloud account. These are the ways DPE can run Terraform for that account.

| Option | How it works | Strengths | Weaknesses |
|---|---|---|---|
| A. Terraform CLI workspaces on one shared backend | One backend, one workspace per tenant and environment | Simple, one place | Weak isolation: one credential set can reach every tenant's state. HashiCorp advises against CLI workspaces for strong isolation. Not suitable here |
| B. State in the tenant's account (recommended default) | Worker assumes a tenant-provided role. State bucket or container and lock table (S3 + DynamoDB or S3 lockfile, GCS, Azure Blob) live in the tenant account. One state key per environment | Strongest isolation, state stays in the customer's account and under their encryption keys, supports data residency, no DPE-held state | Tenant must provide a bootstrap (bucket, lock, role). DPE ships a bootstrap module for them to run |
| C. Tenant's existing HCP Terraform / Terraform Enterprise workspace | DPE triggers runs through the workspace API, using the tenant's workspace, variables and policies | Reuses what the tenant already has, including Sentinel/OPA and run tasks, no state at DPE | Extra dependency and licence cost, run logs and approvals must be reconciled with DPE's approval flow |
| D. DPE-managed state | State stored by DPE, encrypted per tenant with a tenant key | Zero setup | DPE holds sensitive state. Only for local development and proof of concept |

Decision: implement B as the default, C as the bring-your-own-workspace option for tenants who already use it, and D for local development only. All strategies sit behind one interface, so the worker is unaware of which is in use. The configuration is OpenTofu-compatible.

```python
class StateBackend(Protocol):
    strategy: str   # "tenant_account" | "tfc_workspace" | "platform_managed"
    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck: ...  # access, lock, encryption
    def init_config(self, ctx: RenderContext) -> dict: ...   # backend block or workspace reference
    def acquire_lock(self, ctx: RenderContext) -> LockHandle: ...
```

```mermaid
flowchart LR
    W[Worker job] --> SB{StateBackend}
    SB -->|tenant_account| TA[Assume tenant role<br/>state + lock in tenant account]
    SB -->|tfc_workspace| TFC[Tenant HCP Terraform workspace<br/>remote run]
    SB -->|platform_managed| PM[DPE storage<br/>dev and PoC only]
    TA --> ACC[(Tenant cloud account)]
    TFC --> ACC
```

### Request flow with tenant context

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant R as Repository
    participant P as PostgreSQL
    C->>A: Request + bearer token
    A->>A: Authenticate, derive TenantContext(tenant, user, role)
    A->>A: Authorize role for route
    A->>R: Call with TenantContext
    R->>P: SET app.tenant_id; query
    P-->>R: Rows of tenant only
    R-->>A: Result
    A->>R: Append AuditEvent
    A-->>C: Response
```

### Deployment lifecycle

```mermaid
stateDiagram-v2
    [*] --> Draft: Blueprint version saved
    Draft --> Validated: schema + contract ok
    Validated --> PlanQueued: plan requested
    PlanQueued --> Planned: worker succeeds
    PlanQueued --> Failed: worker fails after retries
    PlanQueued --> Cancelled: user cancels
    Planned --> PolicyChecked: policies evaluated
    PolicyChecked --> Approved: approver (no blocking failure)
    PolicyChecked --> Rejected: blocking failure or approver rejects
    Approved --> ApplyQueued: apply requested (same plan and version)
    ApplyQueued --> Applied
    ApplyQueued --> Failed
    Applied --> [*]
    Failed --> [*]
    Cancelled --> [*]
    Rejected --> [*]
```

### Route to live (governance)

```mermaid
flowchart LR
    BP[Blueprint version N] --> CR[Change Request<br/>plan, policy, cost, security evidence]
    CR --> DEV[Dev: apply]
    DEV --> STG[Test/Stage: requires N applied in dev]
    STG --> IP[Implementation Package<br/>plan, rollback, test evidence]
    IP --> SN[ServiceNow change ticket<br/>created via API or imported]
    SN --> APPR[CAB approval in ServiceNow]
    APPR --> G{Prod gate}
    G -->|N distinct approvers,<br/>change window open,<br/>no freeze, ServiceNow ticket<br/>approved and in window| PRD[Prod: apply]
    PRD --> UPD[Update ticket with outcome and evidence link]
    G -->|emergency| BG[Break-glass:<br/>admin approval + reason]
    BG --> PRD
    BG --> REV[Post-change review task]
    PRD --> EV[Evidence bundle stored and exportable]
    PRD --> DR[Scheduled drift detection]
    DR -->|drift in prod| INC[Incident + notification]
```

### Incident-to-fix loop

```mermaid
flowchart LR
    M[DataObs monitor fires] --> I[Incident recorded for tenant]
    I --> UI[Shown in console]
    UI --> AN[Analyze: agent summarizes causes + evidence]
    AN --> RA[Propose RemediationAction]
    RA --> BP[Blueprint change version N+1]
    BP --> L[Plan, policy, approval, apply]
    L --> V[Observe next window]
    V --> C{Incident cleared?}
    C -->|yes| D[Mark resolved, link run]
    C -->|no| UI
```

## Components and Interfaces

### Workstream map

| # | Workstream | Owned paths | Exposes | Consumes |
|---|---|---|---|---|
| 1 | Control plane, tenancy and governance | `src/dpe_api/` (except store, gateway) | REST API v1, `TenantContext` | Repository, Registry, Gateway |
| 2 | State and migrations | `src/dpe_store/`, `migrations/` | `Repository` protocol, RLS policies | PostgreSQL |
| 3 | Worker and state backends | `src/dpe_worker/`, `src/dpe_state/`, `src/dpe/runner.py` | `JobQueue`, `JobRunner` | Repository, Registry, Secrets |
| 4 | AWS adapter | `src/dpe_providers/aws/`, `terraform/aws/` | `ProviderAdapter` | Contract |
| 5 | GCP adapter | `src/dpe_providers/gcp/`, `terraform/gcp/` | `ProviderAdapter` | Contract |
| 6 | Azure adapter | `src/dpe_providers/azure/`, `terraform/azure/` | `ProviderAdapter` | Contract |
| 7 | Observability, delivery and SRE | `src/dpe_obs/` (gateway, delivery, sre), `ansible/roles/otel/`, `helm/dataobs-embed/` | `ObservabilityGateway`, collector templates, delivery and SRE services | DataObs API, Elasticsearch/Kibana |
| 8 | Agents | `src/dpe_agents/` | `Agent` protocol, `LLMProvider` | Gateway (read), Repository (audit) |
| 9 | Frontend | `frontend/` | Console UI | REST API v1 |
| 11 | External connectors | `src/dpe_connectors/` (registry, snowflake, plugin loader), `docs/contracts/connector-contract.md` | `Connector`, `ConnectorRegistry` | Repository, Secrets, Worker, Gateway |
| 10 | Quality, delivery, licensing and branding | `branding/`, `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md`,  `.github/`, `tests/e2e/`, `helm/dpe/`, `Dockerfile`, `docs/contracts/` | CI, charts, contract docs | All |

Shared contracts live in `docs/contracts/` and are versioned: `provider-contract.md`, `rest-api-v1.yaml` (OpenAPI), `repository.md`, `observability-gateway.md`, `agent-protocol.md`, `tenancy.md`. A workstream may start only after the contract it consumes exists in its first version.

### Tenancy and authentication (`dpe_api`)

```python
@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    user_id: str
    role: Role            # viewer | builder | approver | admin
    tenant_status: TenantStatus  # active | suspended

class Authenticator(Protocol):
    def authenticate(self, authorization: str | None) -> TenantContext: ...
```

- `OidcAuthenticator` validates JWTs against the tenant's issuer (JWKS cache), maps group claims to roles using the tenant's mapping.
- `TokenAuthenticator` resolves static API tokens stored hashed in the database. The legacy `DPE_API_TOKEN` and `DPE_API_USERS` environment variables map to a default tenant.
- A FastAPI dependency `tenant_ctx` is the only way routes obtain tenant identity. Routes never accept `tenant_id` from the body; a path or body `tenant_id` that differs from the context returns 403.
- A `require(permission)` dependency checks a static role-to-permission matrix. Permission `approve` requires role approver or admin. When `separation_of_duties` is enabled, the approval check also compares `requested_by`.
- A suspended tenant causes `require_write` to return 403 for all non-GET methods.

### Repository (`dpe_store`)

```python
class Repository(Protocol):
    def for_tenant(self, ctx: TenantContext) -> "TenantRepository": ...

class TenantRepository(Protocol):
    projects: ProjectRepo; environments: EnvironmentRepo; blueprints: BlueprintRepo
    runs: RunRepo; approvals: ApprovalRepo; connections: ConnectionRepo
    audit: AuditRepo; incidents: IncidentRepo; usage: UsageRepo; quotas: QuotaRepo
```

- `PostgresRepository` opens a transaction, runs `SET LOCAL app.tenant_id = :id` and relies on RLS policies `USING (tenant_id = current_setting('app.tenant_id'))` as a second layer under repository-level filters.
- `InMemoryRepository` implements the same protocol for tests and the unauthenticated local mode.
- Getting a record owned by another tenant returns `None`, which routes translate to 404, identical to a missing id.
- The audit repository exposes `append` and `list` only. Database role used by the API has no UPDATE or DELETE on `audit_events`. Hash chaining of events (each event stores the hash of the previous one per tenant) makes tampering evident.

### Provider contract and registry (`dpe_providers`)

```python
class ComponentType(str, Enum):
    streaming = "streaming"; rdbms = "rdbms"; search = "search"
    object_storage = "object_storage"; compute = "compute"; observability = "observability"

@dataclass(frozen=True)
class Capability:
    component: ComponentType
    modes: frozenset[str]            # e.g. {"managed","self_managed","serverless"}

class ProviderAdapter(Protocol):
    provider_id: str
    contract_version: str
    def capabilities(self) -> list[Capability]: ...
    def validate(self, component: ComponentSpec) -> list[ValidationError]: ...
    def render(self, blueprint: Blueprint, ctx: RenderContext) -> RenderedArtifacts: ...
    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck: ...
    def backend_config(self, ctx: RenderContext) -> dict: ...

class ProviderRegistry:
    def register(self, adapter: ProviderAdapter) -> None: ...
    def get(self, provider_id: str) -> ProviderAdapter: ...
    def list(self) -> list[ProviderInfo]: ...
```

- `RenderedArtifacts` holds `tfvars`, a module path, config management inputs, and a tag map. `RenderContext` always includes `tenant_id`, `project_id`, `environment_id`. Adapters must apply the tag map `{dpe_tenant, dpe_project, dpe_environment}` to every taggable resource.
- Terraform becomes one module per component per provider (`terraform/{provider}/modules/{component}`), with a thin root module composed from the Blueprint. Existing `main.tf` files are refactored into modules without changing defaults.
- Azure gains network (VNet, subnets, NSGs), private endpoints and observability so it matches AWS and GCP capabilities.
- Conformance suite `tests/provider_contract/` parametrized over the registry: capability declaration, schema validation of every component, render output tagging, private-network defaults (checked from `terraform show -json` of a plan with mock credentials), and secret-free outputs.
- VMware adapter (later) targets vSphere through the Terraform vSphere provider with the same contract.

### Control plane API (`dpe_api`)

API v1 resources, all tenant-scoped:

| Resource | Routes (summary) |
|---|---|
| Tenants (platform admin) | `POST /v1/tenants`, `POST /v1/tenants/{id}/suspend` |
| Workspaces, Projects, Environments | CRUD under `/v1/workspaces`, `/v1/projects`, `/v1/environments` |
| Providers | `GET /v1/providers` (registry listing with capabilities) |
| Connections | `POST /v1/connections`, `POST /v1/connections/{id}/verify` |
| Blueprints | `POST /v1/blueprints` (new version), `POST /v1/blueprints/validate`, `GET /v1/blueprints/{id}/versions` |
| Policies | `GET/PUT /v1/policies`, `POST /v1/policies/evaluate` |
| Accounts and state | `POST /v1/accounts`, `POST /v1/accounts/{id}/verify`, `PUT /v1/environments/{id}/state-backend`, `POST /v1/state-backends/{id}/verify` |
| ServiceNow and packages | `PUT /v1/integrations/servicenow`, `POST /v1/change-requests/{id}/package`, `GET /v1/change-requests/{id}/package?format=json\|csv\|md`, `POST /v1/change-requests/{id}/ticket` |
| Delivery and DevSecOps | `POST /v1/hooks/delivery/{source}` (signed), `POST /v1/security/findings/import`, `GET /v1/delivery/runs`, `/v1/delivery/dora`, `/v1/security/findings` |
| SRE | `GET/PUT /v1/slos`, `/v1/alert-rules`, `/v1/anomaly-jobs`, `GET /v1/alerts/zero-metrics`, `PUT /v1/oncall/schedules`, `POST /v1/standing-approvals`, `GET /v1/nightshift/handovers` |
| Governance | `GET/PUT /v1/governance/profiles/{environment_id}`, `GET/PUT /v1/projects/{id}/promotion-path`, `POST /v1/change-requests`, `GET /v1/change-requests/{id}`, `POST /v1/change-requests/{id}/break-glass`, `GET /v1/change-requests/{id}/evidence`, `POST /v1/freezes` |
| Deployments | `POST /v1/deployments/plan`, `/apply`, `/destroy`, `/{id}/approve`, `/reject`, `/cancel`, `GET /{id}`, `/{id}/logs` |
| Observability | `GET /v1/observability/resources`, `/health`, `/metrics`, `/logs`, `/traces`, `/lineage`, `/quality`, `/streams` |
| Incidents | `GET /v1/incidents`, `POST /v1/incidents/{id}/analyze`, `POST /v1/incidents/{id}/remediations` |
| Connectors | `GET /v1/connectors`, `PUT /v1/integrations/connectors/{platform}` (admin credential ref), `POST /v1/access-requests`, `GET /v1/access-requests/{id}`, `POST /v1/access-requests/{id}/approve`, `/reject`, `/revoke`, `GET /v1/access-grants`, `POST /v1/connector-plugins` |
| Agents | `POST /v1/agents/workflow`, `/v1/agents/{type}` |
| Audit and usage | `GET /v1/audit/events`, `GET /v1/usage` |
| Webhooks | `POST /v1/hooks/dataobs/incidents` (signed, resolves tenant from registration) |

Legacy unversioned routes (`/projects`, `/deployments/...`) remain as thin aliases bound to the default tenant until the documented deprecation date.

Apply guard, evaluated in one function `can_apply(run_plan, approval, blueprint_version, action)`:
the approval must exist, be approved, have type matching the action (`apply` or `destroy`), reference the plan run id, and the Blueprint version of the plan must equal the version being applied.

### Governance (`dpe_api/governance`)

```python
class GovernanceProfile(BaseModel):
    required_approvals: int                 # N distinct approvers
    allowed_windows: list[ChangeWindow]     # empty = always allowed
    freeze_active: bool
    require_ticket: bool
    ticket_system: str | None               # "servicenow" | "jira" | None
    allow_standing_approvals: bool          # default False for production
    drift_schedule: str | None              # cron
    require_predecessor_applied: bool

class GovernanceGate(Protocol):
    def evaluate(self, cr: ChangeRequest, profile: GovernanceProfile, now: datetime) -> GateResult: ...

class PromotionService:
    def predecessor(self, project_id: str, environment_id: str) -> str | None: ...
    def is_promotable(self, project_id: str, environment_id: str, blueprint_version: int) -> bool: ...
```

- `GovernanceGate.evaluate` is a pure function over the change request, profile and clock. It returns the list of unmet conditions: missing predecessor apply, approvals fewer than N distinct approver users, outside window, freeze active, missing or invalid ticket, blocking policy failure. Apply is allowed only when the list is empty. `can_apply` calls the gate.
- Distinct approvers are counted by user id, and the requester is excluded when separation of duties is on.
- Break-glass creates a `ChangeRequest` of kind `break_glass` that skips the predecessor, window and freeze checks but requires an admin approval, a non-empty reason, and creates a `review_task`. It never skips policy blocking failures on security rules marked `non_overridable`.
- Ticket validation uses a `TicketClient` protocol (ServiceNow, Jira). Failures to reach the ticket system block apply except for break-glass.
- Evidence bundle: on terminal state the system writes a JSON bundle (plan, policy results, approvals, cost, logs, ticket) to object storage in the tenant account when available, otherwise to platform storage encrypted per tenant, and records its checksum.
- Drift detection: a scheduled worker job runs `plan -refresh-only` using the environment's `StateBackend`. A non-empty diff creates a `drift_finding`; for production environments it also creates an `Incident`. Drift jobs never apply.
- Default profile: one approval for production environments, none for others; tenants may tighten but the platform minimum for production stays one approval.

### Install modes for DPE itself

| Mode | Use | Components | Upgrade and rollback |
|---|---|---|---|
| Kubernetes (Helm chart `helm/dpe`) | Production and larger pilots | API, frontend, worker, scheduled worker as Deployments; Terraform jobs as Kubernetes Jobs; external PostgreSQL | `helm upgrade` after the migration job; `helm rollback` (migrations are forward only and backward compatible for one release) |
| Single host (docker-compose) | Pilots and evaluations | The same images; optional bundled PostgreSQL for evaluation only | Pull new image tags, run migrations, restart; roll back by restoring the previous tags |
| Self-managed VMs (no containers) | Customers that do not allow containers | Ansible role `ansible/roles/dpe` installs a Python virtual environment per component, systemd units for API, worker and scheduled worker, and the built frontend behind Nginx; external PostgreSQL | Role installs a new versioned release directory and switches a `current` symlink; rollback switches it back |

All modes read the same settings (environment variables, documented in `.env.example`) and run the same Alembic migrations. Secrets stay references in every mode.

### Worker (`dpe_worker`)

```python
class JobQueue(Protocol):
    def enqueue(self, run_id: str, ctx: TenantContext) -> None: ...
    def claim(self, worker_id: str) -> Job | None: ...
    def heartbeat(self, job_id: str) -> None: ...
    def complete(self, job_id: str, status: JobStatus) -> None: ...
    def request_cancel(self, job_id: str) -> None: ...

class JobRunner(Protocol):
    def run(self, job: Job, ctx: TenantContext, secrets: SecretResolver) -> JobResult: ...
```

- Workers claim jobs with `SKIP LOCKED`, run each in a subprocess (or a Kubernetes Job in the Helm deployment) with an empty environment plus only the resolved credentials of the job's tenant connection.
- Retry policy: retryable errors (network, throttling, lock contention) retry with exponential backoff up to `max_attempts`; validation and policy errors do not retry.
- Cancellation sets a flag the runner polls; the subprocess receives SIGTERM, then SIGKILL after a grace period.
- Recovery: a job whose heartbeat is stale is marked `interrupted` and either requeued (plan) or failed with state `needs_review` (apply, to avoid blind re-applies).
- Logs are written as structured JSON lines to `run_logs` with sensitive-value redaction applied before write.
- Working directory `/work/{tenant}/{project}/{environment}/{run}`; the state key is `tenants/{tenant}/projects/{project}/envs/{environment}` within the environment's `StateBackend`.
- Before running, the worker checks that the run's account equals the account bound to the environment, that the `StateBackend` is `active`, and that the lock can be acquired. Any failure ends the run before Terraform makes a change.
- The worker assumes one role in one account per job. Jobs never receive credentials for a second account.

### Secrets (`dpe/secrets.py`, extended)

```python
class SecretResolver(Protocol):
    def resolve(self, ref: SecretRef, ctx: TenantContext) -> SecretValue: ...
```

- Backends: AWS Secrets Manager, GCP Secret Manager, Azure Key Vault, and `env` (dev mode only). A reference carries a `scope` (tenant id) and the resolver refuses mismatches.
- `SecretValue` has a `__repr__` that never prints the value. A central `Redactor` knows every value resolved in the current job and replaces occurrences in logs, outputs and errors.

### Observability integration (`dpe_obs`)

**Observability backend for the pilot.** For `v0.1.0-pilot` the backend is Elasticsearch and Kibana 9.6 used directly. DataObs is added later behind the same `ObservabilityGateway`.

| Piece | Pilot (Elasticsearch direct) | Later (DataObs) |
|---|---|---|
| Telemetry path | OTel collector exports straight to Elasticsearch 9.6 (OTLP or the Elasticsearch exporter), keeping `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component` | Collector exports to DataObs |
| Resource registration | DPE creates the tenant's index templates, data streams and Kibana space, and records each Platform_Resource | DataObs registration API |
| Incident source | Kibana alerting rules in the tenant's space call the signed DPE incident webhook | DataObs incident webhook |
| Data quality, lineage, pipelines | Not available; the console hides these views and says they arrive with DataObs | DataObs views |

**Bundled and external modes.** `DPE_ELASTICSEARCH_MODE` is `external` (default, customer endpoints) or `bundled` (pilot only: single-node Elasticsearch and Kibana 9.6 installed by Helm, compose or Ansible with TLS, authentication, official pinned artifacts and a generated DPE API key). The bundled stack starts the Elastic trial only when the operator sets the trial flag. Both modes use the same DPE settings. **License detection:** the gateway reads `GET /_license` (type, status, expiry) and reports it in `GET /v1/observability/status`; alerting, SLO and anomaly need the 9.6 version and an active trial, platinum or enterprise license, otherwise each disabled capability has a reason (`license_basic`, `license_expired`, `license_unknown`, `version_unsupported`). **Post-apply wiring:** after a successful apply the worker registers the tenant's resources and creates the default alert rules. **Signal token:** Kibana alerts call the incident webhook with a per-tenant static token from its own SecretRef (not the HMAC registration secret); the payload is not trusted and alerts are pulled through the tenant-scoped gateway.
Index patterns stay `dataobs-{tenant}-*` (plus `-delivery-*` and `-security-*`), so DataObs can later write to the same indices with no telemetry migration. A `ObservabilityBackend` setting (`elasticsearch` or `dataobs`, default `elasticsearch`) selects the telemetry path, registration and incident source. The gateway query rules do not change.

- **Collector config renderer**: Jinja template producing an OTel collector config whose exporter endpoint, tenant header (`X-DataObs-Tenant`), and resource attributes (`dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component`) are set from the render context. The existing `otel-config.yml.j2` is extended.
- **Registration client**: after a successful apply, registers each Platform Resource in DataObs with identifiers.
- **Observability Gateway** (`ObservabilityGateway` protocol): methods `health(resource_ids, range)`, `metrics(...)`, `logs(...)`, `traces(...)`, `lineage(...)`, `quality(...)`, `streams(...)`, `incidents(...)`. Every method takes a `TenantContext`. Implementation builds Elasticsearch queries by wrapping the request in a `bool` query whose `filter` contains `term: dpe.tenant = ctx.tenant_id` and targets only index patterns `dataobs-{tenant}-*`. Caller-supplied filters are placed under `must` and can never remove the tenant filter. Raw Elasticsearch query pass-through is not exposed.
- **Health derivation**: a pure function `derive_health(observations, now, staleness) -> HealthStatus(state, evidence)` where state is `healthy | degraded | unhealthy | unknown`. No observations, or only stale ones, give `unknown`. Evidence lists source, observation time and metric.
- **Run telemetry**: the API and worker emit OTel spans and metrics for each Deployment_Run state transition.
- **Dedicated mode**: an IaC component `observability` with `mode=dedicated` provisions Elasticsearch/Kibana in the tenant's target; shared mode uses the platform DataObs.
- **Default monitors**: a catalog file `monitors/default.yaml` (Kafka consumer lag, database health, search cluster health, job failures) is applied per tenant on first deploy.
- **Degraded handling**: gateway calls use timeouts and a circuit breaker; failures return `observability_status=degraded` and never raise into the deployment flow.
- **Incident intake**: webhook with HMAC signature maps the DataObs tenant to the DPE tenant and creates an `Incident`.

### ServiceNow change integration (`dpe_api/governance/servicenow`)

```python
class TicketClient(Protocol):
    def create_change(self, pkg: ImplementationPackage) -> TicketRef: ...
    def get_change(self, ref: TicketRef) -> TicketState: ...   # state, planned_start, planned_end, references
    def update_change(self, ref: TicketRef, outcome: ChangeOutcome) -> None: ...

class TicketState(BaseModel):
    state: Literal["new","assess","authorize","approved","scheduled","implement","review","closed","cancelled"]
    planned_start: datetime; planned_end: datetime
    change_request_id: str | None     # custom field holding the DPE change request id
```

- Production gate: ticket state must be `approved` or `scheduled` (tenant-configurable mapping to its ServiceNow workflow), `planned_start <= now <= planned_end`, and the ticket's `change_request_id` must equal the DPE Change_Request id. Cancelled, closed, other states or an expired window fail the gate.
- Implementation Package: `ImplementationPackageBuilder` creates, for dev and test changes, a package with sections: summary, Blueprint diff, plan summary, implementation steps (ordered, from the plan), rollback plan (previous Blueprint version and the steps to revert), test evidence (runs, policy and security results from lower environments), risk, cost, and affected resources. Output formats are ServiceNow Table API JSON (for direct creation), a ServiceNow import-set CSV, and a human-readable PDF/Markdown. Packages are versioned with the Change_Request.
- Direct creation: if the tenant configured the integration (instance URL, OAuth client reference via `SecretRef`, field mapping), `create_change` posts to the `change_request` table and stores the ticket number. Otherwise the user downloads the file.
- After a production apply, `update_change` posts the outcome and the evidence link.
- Field mappings and state mappings are tenant configuration, so different ServiceNow workflows (normal, standard, emergency) can be supported. Break-glass maps to an emergency change and still needs a ticket reference recorded within a configurable time after the change.

### Delivery and DevSecOps observability (`dpe_obs/delivery`)

- Ingestion paths: (1) OpenTelemetry CI/CD semantic conventions, using the collector with `dpe.tenant` attributes; (2) signed webhooks for GitHub Actions, GitLab CI, Jenkins and Azure DevOps, each with a normalizer to a common `DeliveryEvent` schema; (3) scanner result importers (SARIF for static analysis and IaC scanners, CycloneDX/SPDX and Trivy-style JSON for dependencies and images, gitleaks JSON for secrets) normalized to `SecurityFinding`.
- Storage: DataObs indices `dataobs-{tenant}-delivery-*` and `dataobs-{tenant}-security-*`. DPE's own deployment runs and change requests are written to the same indices, so DPE-initiated and external pipeline activity appear in one view.
- Webhook endpoint verifies an HMAC signature using a per-tenant secret reference. Invalid signatures return 401 and write a security audit event.
- DORA metrics are computed by a pure function `compute_dora(events, range)`: deployment frequency (successful production deployments per day), lead time (commit time to production deployment time, median), change failure rate (failed or rolled-back changes over total), time to restore (incident open to clear, median). With no events in range the function returns `no_data` rather than zeros.
- Correlation: `correlate(incident, events, window)` returns delivery events and deployment runs on the same Platform_Resource that finished within the window before the incident opened.
- Console views: Delivery overview (deployment state per environment, errors), Pipelines, Security findings and gates, DORA, Change Request detail with linked runs and findings.

### SRE operations on Elasticsearch (`dpe_obs/sre`)

The gateway exposes Elasticsearch and Kibana capabilities in a tenant-scoped way. DPE never gives the browser direct access.

| Capability | Elastic feature used | DPE behavior |
|---|---|---|
| Alerting | Kibana alerting rules and connectors | Default and tenant rules created per tenant space; alerts flow to DPE for grouping |
| Anomaly detection | Machine learning anomaly detection jobs | Jobs for key metrics (consumer lag, query latency, error rate); anomalies shown on resource view |
| SLOs | Kibana SLOs with burn rate rules | SLO definitions per platform resource; budget and burn rate in the console |
| Cases | Kibana Cases | Incident to Case link for collaboration and history |
| Search and analysis | ES\|QL and Lens-style aggregations | Saved analysis queries run by the gateway with the tenant filter |
| Synthetic and APM | Elastic Synthetics, APM | Optional checks and traces for tenant-deployed services |
| Security findings | Elastic Security detections | Optional source of DevSecOps findings |

- Tenant isolation uses a Kibana space per tenant, role mappings per tenant, and index patterns `dataobs-{tenant}-*`. For tenants in dedicated mode, a separate deployment is used.
- **Alert_Zero**: an `AlertCorrelator` receives alerts, computes a fingerprint (rule id, resource id, symptom key), and groups alerts with equal fingerprint inside a sliding window into one Incident with a counter. Suppression rules apply during approved change windows for the affected resources, and every suppressed alert is stored with the reason. Metrics shown: volume, deduplication ratio (1 minus incidents over alerts), suppressed count, and actionable backlog (open incidents needing action).
- **Night_Shift**: a scheduler triggers outside tenant business hours (set in tenant settings). For each new Incident it (1) runs `IncidentAnalysisAgent`, (2) looks up the on-call user in the schedule, (3) checks `RunbookCatalog` for a runbook for the symptom, (4) executes the runbook only when an unexpired `StandingApproval` covers it, through the normal worker path and not through an agent, (5) otherwise pages the on-call user. At the end of the shift it builds a handover report.
- **Standing approvals**: created by a user with the approver role, with scope (environment, resource types, runbook ids), a risk ceiling of `low`, an expiry and a maximum count. They are not allowed for environments whose Governance_Profile sets `allow_standing_approvals=false`, which is the default for production.
- Runbooks are declarative: a Blueprint patch or a worker action (restart, scale within limits) with preconditions and verification checks.

### External platform connectors (`dpe_connectors`)

DPE also connects tenants to platforms that already exist, such as Snowflake. This follows the provider adapter pattern, but a connector manages access to an existing platform and does not provision infrastructure.

```python
class Connector(Protocol):
    platform_id: str                 # "snowflake", "databricks", "bigquery", ...
    contract_version: str
    def capabilities(self) -> ConnectorCapabilities: ...        # access modes, scope types, auth methods
    def verify(self, admin_ref: SecretRef, resolver: SecretResolver) -> ConnectorCheck: ...
    def plan_grant(self, req: AccessRequest) -> GrantPlan: ...    # exact statements or API calls, previewable
    def apply_grant(self, plan: GrantPlan, admin_ref: SecretRef, resolver: SecretResolver) -> GrantResult: ...
    def revoke_grant(self, grant: AccessGrant, admin_ref: SecretRef, resolver: SecretResolver) -> None: ...
    def health(self, grant: AccessGrant) -> HealthStatus: ...
    def usage_telemetry(self, grant: AccessGrant, since: datetime) -> list[UsageEvent]: ...

class ConnectorRegistry:
    def register(self, c: Connector) -> None: ...
    def get(self, platform_id: str) -> Connector: ...
    def list(self) -> list[ConnectorInfo]: ...
```

**Access request lifecycle**

```mermaid
stateDiagram-v2
    [*] --> Submitted: user submits request
    Submitted --> PolicyChecked: policy engine evaluates
    PolicyChecked --> PendingApproval
    PendingApproval --> Approved: tenant approver + data owner (if defined)
    PendingApproval --> Rejected: any approver rejects
    Approved --> Granting: governed job runs plan_grant, apply_grant
    Granting --> Active: grant created, resource registered
    Granting --> Failed
    Active --> ReviewDue: review period elapsed
    ReviewDue --> Active: review completed
    ReviewDue --> Revoked: grace period elapsed
    Active --> Expired: duration elapsed
    Active --> Revoked: user or admin revokes
    Expired --> [*]
    Revoked --> [*]
    Rejected --> [*]
```

**Snowflake connector (first release)**
- Authentication: key-pair or OAuth. The tenant's integration administrator supplies a `SecretRef` for an admin identity with only the privileges needed to manage roles and grants. DPE never stores passwords.
- Grant model: for each Access_Request the connector creates a dedicated Snowflake role `DPE_<tenant>_<request>`, grants only the approved privileges on the approved scope (database, schema, tables, warehouse usage), maps the role to a service identity or user bound to the tenant, and sets an expiry. Read mode grants `USAGE` and `SELECT`. Write mode adds `INSERT`, `UPDATE`, `DELETE` where requested. No `OWNERSHIP`, `ACCOUNTADMIN` or `MANAGE GRANTS` is ever generated.
- `plan_grant` returns the exact SQL statements for preview in the approval screen. `apply_grant` runs them; `revoke_grant` drops grants and the role.
- Network: supports Snowflake private connectivity (AWS PrivateLink, Azure Private Link, GCP Private Service Connect) as configuration where the tenant has it.
- Telemetry: `usage_telemetry` reads `ACCOUNT_USAGE` views (query history, login history, credit usage) filtered by the DPE role, and sends them to DataObs under the tenant.
- Resource registration: an active grant becomes a `platform_resource` of type `external_platform`, so health, usage, incidents and SLOs show in the console like any other resource.

**Governance and access control**
- Approval needs a tenant approver, plus the data owner when the connector catalog entry defines one. Separation of duties applies: the requester cannot approve.
- Production external environments flagged as `production` allow write mode only when the tenant's governance profile has `allow_external_write=true`.
- Access reviews: a scheduler creates review tasks per active grant at the tenant's interval. A grant that has not been reviewed by the end of the grace period is revoked.
- Everything is audited: request, approvals, grant statements (secret-free), revocation.

**Connector plugins**
- A plugin is a package with `manifest.json` (id, version, platform id, contract version, requested capabilities and permissions, entry point, hash) and a detached signature.
- Install verifies the signature against trusted keys, checks the manifest against the Connector_Contract schema, and rejects any permission outside the allowed set (no filesystem or network access beyond declared endpoints). Plugins run in the worker sandbox, never in the API process.
- Further connectors (Databricks, BigQuery, Redshift, Kafka-compatible SaaS, SaaS tools) use the same contract and the `add-connector` skill.

### Licensing and branding

- **License:** `LICENSE` is replaced by a proprietary license in the same form as DataObs: owned by KJC InfoTech Limited, source visible but no right to use, copy, modify or distribute without written permission. `NOTICE` and `THIRD_PARTY_LICENSES.md` list dependencies. `pyproject.toml` and `frontend/package.json` declare `license` as proprietary with the owner. The README license section and CHANGELOG record the change. A CI step (`pip-licenses`, `license-checker`) fails on licenses outside an approved allowlist. Copies of earlier versions that were released under MIT keep the license they were received under, so the owner should confirm the change with legal counsel before publishing.
- **Notices in outputs:** a single `notice()` helper produces the copyright line, used by the implementation package builder, evidence bundles, handover reports, API docs and the UI footer.
- **Branding assets:** `branding/` holds the KJC InfoTech logo (SVG, light and dark), favicon set, color palette and usage rules (`branding/README.md`). The frontend imports them from this one place.

### UI design system and experience (`frontend/src/design`)

- Tokens: color (brand, semantic status colors, neutral scale), type scale, spacing, radius, elevation, motion durations. Light and dark themes defined by token maps; theme stored in local storage and respects the OS setting by default.
- Components: app shell (top bar with KJC InfoTech logo and tenant badge, collapsible side navigation), cards, data tables with sorting and filters, status pills with evidence popovers, stepper, drawers, toasts, empty and error states with illustrations, skeleton loaders, command palette (`Ctrl/Cmd+K`).
- Visualization: Blueprint topology diagram (React Flow) with live health overlays; time-series charts with a table alternative; SLO burn gauges; DORA tiles; promotion path timeline.
- Landing view: a command center summarizing platforms, incidents, pending approvals, change calendar, delivery health and access requests.
- Branding surfaces: sign-in page, header, favicon and title, about dialog with version and notice, footer, exported documents.
- Quality: Storybook for components, visual regression snapshots for both themes, Lighthouse budget for first meaningful paint under 2 seconds, `prefers-reduced-motion` support, axe checks in CI.

### Agent layer (`dpe_agents`)

- Existing seven agents are kept as the deterministic baseline. Two are added: `IncidentAnalysisAgent` (summarizes causes with evidence references from the gateway) and `RemediationAgent` (proposes `RemediationAction`s as Blueprint diffs).
- `LLMProvider` protocol (`complete(prompt, tools) -> str`) with a `RedactingLLMProvider` wrapper that redacts inputs and outputs and falls back to the deterministic implementation on error or timeout.
- Agent tool allowlist is a constant set `{read, generate, validate}`. The registry refuses to register an agent that declares any other permission, and the API exposes no route that lets an agent trigger apply.
- Each invocation appends an `AuditEvent` through the repository and records `Usage` for quota accounting.

### Frontend (`frontend/`)

New structure:

- `auth/` OIDC login, token handling, tenant switcher (for users in several tenants).
- `build/` existing wizard extended: provider list from `/v1/providers`, components filtered by capabilities, environment step, policy and cost panels, approval screen.
- `monitor/` Observability_Module: resource inventory, resource detail (metrics, logs, traces, incidents, runs), streams, pipelines and jobs, data quality, lineage, incidents. Charts use a single chart library with accessible table alternatives.
- `fix/` incident detail with analysis, remediation proposals, and the linked plan and approval flow.
- `admin/` users and roles, connections, accounts and state backends, policies, quotas, notification channels, observability mode.
- `delivery/` deployment state per environment, pipelines, DORA, security findings and gates.
- `sre/` SLOs and burn rates, alert rules, anomalies, Alert_Zero metrics, on-call schedules, standing approvals, night shift handover reports.
- `govern/` governance profiles, promotion path view, change requests with evidence, change windows and freezes, break-glass flow, drift findings, evidence export.
- API client generated from `rest-api-v1.yaml`. A mock client remains for local development.
- Role-aware route guards and component visibility derived from the permission matrix returned by `GET /v1/me`.
- Health UI components accept `HealthStatus` and show "No data" for `unknown`, never a green state.

### Kiro delivery assets (`.kiro/`)

| Asset | Files |
|---|---|
| Steering (always) | `product.md`, `tech.md`, `structure.md`, `multitenancy.md`, `security-and-secrets.md`, `testing.md` |
| Steering (conditional) | `provider-contract.md` (fileMatch `src/dpe_providers/**`, `terraform/**`), `dataobs-integration.md` (fileMatch `src/dpe_obs/**`, `ansible/roles/otel/**`), `frontend.md` (fileMatch `frontend/**`), `parallel-delivery.md` (manual) |
| Skills | `add-provider-adapter`, `add-component-type`, `add-tenant-scoped-endpoint`, `add-dataobs-monitor`, `write-db-migration` |
| Agents | `control-plane-agent`, `store-agent`, `worker-agent`, `aws-adapter-agent`, `gcp-adapter-agent`, `azure-adapter-agent`, `observability-agent`, `agents-agent`, `frontend-agent`, `quality-delivery-agent`; each lists owned paths, forbidden paths, consumed contracts and the skills it uses |
| Hooks | PostFileSave: run targeted tests for the saved path; PreToolUse (write): block writes outside the active agent's owned paths; Stop or pre-commit: secret scan with gitleaks; PostFileSave on `*.tf`: check that tenant tags are present |
| Process | `docs/delivery/parallel-workstreams.md` with branch naming `ws-<n>/<topic>`, contract-first rule, CODEOWNERS per path |

## Authentication realms

Each Tenant has an ordered chain of realms, as in Elasticsearch. A platform chain serves operators. Login first identifies the Tenant (email domain or slug through `GET /v1/auth/discover`), then only that Tenant's realms run. Bearer tokens are routed by (issuer, audience), which is unique across the oidc and jwt realms of all Tenants. A realm that recognises a credential and rejects it ends the chain (fail closed); an unrecognised credential gets the generic 401. Hashed static API tokens stay in the chain unchanged.

Realm types: `native` (local accounts), `oidc` (customer identity provider, discovery with SSRF checks), `jwt` (service accounts, JWKS URL or pinned public keys, `sub` pattern, maximum token lifetime).

Tables (migration 0009): `auth_realms` (`tenant_id` NULL for a platform realm), `role_mappings`, `local_users`, `auth_sessions`, `auth_signing_keys` (platform only). Tenant tables carry `tenant_id`, forced RLS and `tenant_isolation`. A role mapping holds `roles` and composable `all`, `any`, `except` and `field` rules; the highest matching role wins and no match means no access. Existing tenant `oidc_issuer`, `oidc_audience` and group settings are copied into an `oidc-migrated` realm and mappings.

Routes (`/v1/auth`): `realms` (list, create, update, delete, `order`, `{id}/test`), `role-mappings` (CRUD, `preview`), `users` (admin CRUD, `unlock`), `discover`, `jwks`, `login`, `refresh`, `logout`, `mfa/enroll`, `mfa/verify`, `password/change`, and `platform/login` and `platform/realms` for operators. Realm and mapping changes need the admin role. Every mutation, login, failure, lockout and MFA step writes an audit event without secret material.

Tokens and keys: native login issues 15 minute access tokens signed by a DPE signing key and rotating refresh tokens with reuse detection. The signing key sits behind a SecretRef, carries a `kid`, rotates with an overlap window and is published at `GET /v1/auth/jwks`. The tenant claim comes from the realm that issued the token. TOTP secrets and recovery code hashes are never returned after enrolment; recovery codes are shown once. Native login policy is `native_login` in Tenant settings: `enabled`, `break_glass_only` or `disabled`.

Property 7: role mapping rules generalise group mapping. A group-to-role mapping is one rule type, and Property 7 (highest mapped role wins, no mapping means no access) holds for the whole rule language. Property 49 covers the separation between local and external identities.

### Authentication realms: security decisions

Migration 0010 adds `local_users.password_expires_at`, binds existing local roles to identities and copies remaining legacy OIDC settings into realm records.

- Local roles are bound to identities. A local user's role is the mapping `local:<username>` with the rule `all: [realm_id equals <native realm id>, subject equals <local user id>]`. Facts carry `realm`, `realm_id` and `subject` (the verified `sub`, or the local user id). Any rule on an identity field (`subject`, `username`, `email`, `claims.sub`, `claims.preferred_username`, `claims.email`) must be a top-level `all` with a direct `realm` or `realm_id` condition. The API refuses other rules with 422 `mapping_requires_realm`, and the evaluator ignores a stored one. An external token whose `preferred_username`, `email` or `sub` copies a local admin therefore gets nothing from that admin's mapping.
- `email` is a fact for oidc and jwt identities only when the token has `email_verified` true.
- Platform operators are local users of the default tenant named in the platform realm `operators`. The default tenant's admin routes treat them as nonexistent (404; creating a reserved name is a 409). Only a platform token can list, reset, disable or unlock them, through `/v1/auth/platform/users`. The bootstrap writes the operator's password to a platform-scoped reference (`DPE_BOOTSTRAP_PLATFORM_SECRET_REF`) or a file.
- (issuer, audience) uniqueness covers realm records and legacy tenant settings: creating a realm or a tenant whose pair is already bound by either is a generic 409, and the legacy reader refuses a pair named by two tenants.
- One-time passwords (bootstrap, admin reset, host reset) are never printed or logged. They go to a secret reference or to a new 0600 file in `DPE_BOOTSTRAP_DIR` (default `.dpe/bootstrap` in development mode only), and only the path is logged. Without a destination the bootstrap does nothing and says which setting is missing. They expire 24 hours after they are set. First login forces a password change. Platform operators must enrol TOTP before a token is issued. From task 22.15 (pilot), Tenant users (admins included) enrol TOTP only when they choose to or when the Tenant MFA policy names one of their Roles (see "Release 0.2: roles, admin console and onboarding").
- Host recovery: `python -m dpe_api.auth_cli reset-password` (writes the file), `reset-mfa` (removes TOTP and recovery codes, revokes sessions, audited) and `retire-key -- <kid>` (ends the overlap of a rotated signing key after a compromise; the active key must be rotated first).
- Recovery codes are consumed by one atomic repository call (row lock in PostgreSQL), so a code works once under concurrency.
- Signing keys: the overlap is `DPE_AUTH_KEY_OVERLAP_SECONDS` (default 3600) and never shorter than the access-token lifetime. A replica still configured with an older reference does not flip the active key back while the newer key is usable; going back is an explicit rotate. The private key is cached in process memory for at most 5 minutes so a secret-backend outage does not stop sign-in. The public `GET /v1/auth/jwks` is served from a 30 second cache; verification reads the store.
- External key sets: cached for 5 minutes, refetched once per 30 seconds when a token names an unknown `kid` (IdP rotation), and a failed fetch fails fast for 15 seconds.
- Rate limiting: the per-address limiter counts the X-Forwarded-For client only when the socket peer is in `DPE_TRUSTED_PROXIES` (addresses or CIDR ranges); otherwise the peer. Behind an ingress, set it to the ingress address range, or every client shares one bucket.

Deliberate choices, with the reason:

- The address limiter, the TOTP replay guard and the key caches live in each API process. With N replicas the address limit is N times higher and a TOTP code could be replayed once on another replica inside its 90 second window. The per-account failure counter and lockout are persisted and bound guessing regardless of replica count. A shared store (database or Redis) for these would add a write per request; revisit when more than a few replicas run.
- Every failed login for a known tenant writes an audit event, as Requirement 2 requires for every failure. An attacker spread over many addresses can grow the audit chain; the per-address limiter bounds the rate per address, and the events are what detects such an attack. Sampling would hide it.
- Timing is equalised on the password hash: every path runs exactly one argon2 verification (the dummy verify when no hash exists). A known account additionally writes its failure counter, and an unknown tenant skips the audit write. These differences are database writes of a few milliseconds against an argon2 verification of tens of milliseconds and network jitter; they are not equalised with artificial delays.

## Release 0.2: roles, admin console and onboarding

Requirements 2.2, 2.13, 2.18 to 2.22, 17.1 and 25 to 30. Optional MFA, the unknown-Tenant error and the QR code ship in the pilot (task 22.15); everything else ships in release 0.2 (task 24).

### Roles and the user directory (Requirement 2)

Roles work like Elasticsearch roles. A Role is `(name, permissions[], tenant_scope)` where `tenant_scope` is one Tenant id, a list of Tenant ids or `*`. The four built-in Roles become predefined Role records scoped to their Tenant. Users are granted Roles directly (`role_grants`) or through role mapping rules, which now name Roles instead of the fixed role enum.

- Tables (new migration): `roles` (`tenant_id` NULL for platform-owned cross-tenant Roles), `role_grants`. Tenant-owned Roles keep `tenant_id` and RLS. Cross-tenant Roles live with the platform realm records and are writable only through platform routes.
- A Tenant admin can create Roles scoped only to its own Tenant; the API returns 403 for any other scope. Only a platform admin creates multi-tenant or `*` Roles.
- Sign-in stays user name and password. After authentication the Control_Plane computes the Tenants covered by the user's Role_Grants. One Tenant: the token is issued for it. Several: the console shows a Tenant picker and `POST /v1/auth/session/tenant` issues a token for the chosen one. A token is always bound to exactly one Tenant, so `TenantContext`, the repositories and RLS stay single-tenant. Switching Tenant issues a new token.
- `TenantContext.role` becomes `permissions: frozenset[Permission]`, the union of the permissions of the user's Roles that cover the token's Tenant. `require(permission)` checks that set. Separation of duties is unchanged.
- An unknown Tenant at sign-in returns the same generic error as a wrong password, and the console shows "Sign-in failed. Check the tenant, user name and password."

### MFA (Requirement 2.13, 2.20, 2.22)

- Tenant setting `mfa_policy: {required_roles: [role names]}`, empty by default. A Tenant user is asked for MFA only when enrolled or when a held Role is in `required_roles`. Users enrol and remove TOTP from the profile page.
- Platform operators always need MFA.
- The enrolment screen renders the `otpauth://` URI as a QR code in the browser (no server-side image, the URI never leaves the response) plus the manual key.

### Admin console and self-observability (Requirement 25)

- Route `/admin` in the console, with Tenant sections (users, Roles, mappings, realms, MFA policy, connections, state backends, governance, channels, integrations) and platform sections (Tenants, platform realms and operators, cross-tenant Roles, observability backend, license, DPE health).
- DPE instruments the API, worker and scheduler with the OpenTelemetry SDK and exports to the platform collector. Platform data goes to `dpe-platform-*` with no `tenant_id` term and is readable only through platform-token gateway routes. Tenant admins see their own usage, jobs and audit from the existing tenant routes.
- Default platform alerts: API 5xx rate, p95 latency, queue age, failed jobs, database connections, signing key older than its rotation period, license expiring within 14 days, Observability_Backend unreachable.

### Onboarding and account vending (Requirements 17.1, 26)

- Wizard steps: Tenant_Account (existing or new), network CIDRs, capabilities, review plan, submit for approval. Progress is saved as an `onboarding_sessions` record.
- Existing account: the current Cloud_Connection flow with role assumption and read-only verification.
- New account (AWS): a Change_Request of type `account_vending` that runs Terraform with the `aws_organizations_account` resource, or the Control Tower Account Factory, through a role in the customer's management account. The management-account connection is a separate Cloud_Connection with its own role and is used for nothing else. After apply, the new account gets the DPE deploy role and the secrets-reader role from the same run, and its Cloud_Connection is created and verified. Agents never apply; drift detection covers the vended account.

### Network model (Requirement 27)

- Routable_VPC: the customer CIDR (/16 to /24, RFC 1918, no overlap with the Isolated_VPC). Holds internal load balancers, a private NAT gateway and the Transit Gateway or peering attachment. No internet gateway unless a Governance_Profile exception allows egress.
- Isolated_VPC: `100.64.0.0/16` by default (shared address space, never routed to the customer network). Holds every data, compute and endpoint resource. No internet gateway. Outbound to the customer network through the private NAT in the Routable_VPC; AWS services through gateway endpoints (S3, DynamoDB) and interface endpoints (STS, KMS, Secrets Manager, CloudWatch, Logs, ECR, Glue, Athena, Bedrock, SageMaker as selected).
- Security groups deny by default and are generated from each selected service's port list. KMS customer-managed keys per Environment. Flow logs for both VPCs go to the Tenant's indices.
- New policy rules: `network.no_public_ip`, `network.no_igw_in_isolated`, `network.cidr_valid`.

### Capability catalog (Requirement 28)

`docs/contracts/capability-catalog.yaml` maps each capability to one service per provider. Adapters declare the entries they implement; the console reads the catalog through `GET /v1/providers/{id}/capabilities`.

| Capability | AWS | Azure | GCP | IBM Cloud | Oracle Cloud | VMware |
|---|---|---|---|---|---|---|
| Object storage | S3 | Blob Storage / ADLS Gen2 | Cloud Storage | Cloud Object Storage | Object Storage | MinIO |
| Streaming | MSK | Event Hubs (Kafka) | Managed Kafka | Event Streams | Streaming | Kafka |
| Processing | EMR Serverless | Synapse Spark / HDInsight | Dataproc Serverless | Analytics Engine | Data Flow | Spark |
| Relational database | RDS | Azure Database for PostgreSQL | Cloud SQL | Databases for PostgreSQL | Base Database | PostgreSQL |
| Search | OpenSearch Service | Elastic on Azure | Elastic Cloud on GCP | Databases for Elasticsearch | OCI Search | Elasticsearch |
| Generative AI | Bedrock | Azure OpenAI | Vertex AI | watsonx.ai | Generative AI | unavailable |
| Machine learning | SageMaker | Azure Machine Learning | Vertex AI | watsonx.ai | Data Science | unavailable |
| SQL query | Athena | Synapse serverless SQL | BigQuery | watsonx.data | Autonomous Data Warehouse | Trino |
| ETL and catalog | Glue | Data Factory / Purview | Dataflow / Dataplex | DataStage | Data Integration | unavailable |
| Kubernetes | EKS | AKS | GKE | IKS | OKE | Tanzu / vSphere Kubernetes |
| Containers | ECS | Container Apps | Cloud Run | Code Engine | Container Instances | unavailable |

The Baseline_Platform is object storage, streaming, processing, relational database and search. Non-AWS columns stay preview until each adapter is validated.

### Telemetry profiles (Requirement 29)

The observability integration adds a Telemetry_Profile per selected service to the plan:

- AWS metrics: CloudWatch metric streams to Amazon Data Firehose with an Elasticsearch destination, reached privately (no public Firehose endpoint to a public Elasticsearch; when Elasticsearch is not reachable from Firehose privately, the Elastic Agent or EDOT collector in the Isolated_VPC polls CloudWatch instead).
- AWS logs: CloudWatch log subscriptions to the same Firehose, S3 access logs and VPC flow logs through the Elastic AWS integration reading S3 with SQS notifications.
- Hosts, EKS, ECS and EMR: the EDOT (Elastic Distribution of OpenTelemetry) collector, one per node or as a sidecar, exporting OTLP to the Tenant's indices.
- Per service, default dashboards, Alert_Rules and SLO templates installed in the Tenant's Kibana space after apply, through the existing post-apply registration.
- Credentials for the Elasticsearch endpoint are Secret_References resolved in the job.

### Marketplace (Requirement 30)

`docs/contracts/marketplace-manifest.md` defines the manifest: id, version, publisher, capabilities, required permissions, Blueprint fragments, Telemetry_Profile and a detached signature. Install reuses the Connector_Plugin signature check and runs as a Change_Request. Release 0.2 ships the manifest, validator and registry only.

### Steering changes

`product.md` drops "DPE never creates cloud accounts" in favour of governed Account_Vending; `multitenancy.md` states that a token is bound to one Tenant even when Roles span several; `security-and-secrets.md` records optional MFA for Tenant users and mandatory MFA for operators.

## Data Models

Simplified PostgreSQL schema. Every table below carries `tenant_id UUID NOT NULL` with an index, a foreign key to `tenants`, and an RLS policy, except `tenants`.

| Table | Key columns |
|---|---|
| `tenants` | `id`, `name`, `status`, `settings` (separation_of_duties, observability_mode, refresh_interval), `created_at` |
| `users`, `memberships` | `user_id`, `tenant_id`, `role`, `idp_subject` |
| `api_tokens` | `id`, `tenant_id`, `token_hash`, `role`, `expires_at` |
| `workspaces`, `projects`, `environments` | `id`, parent ids, `name`, `provider_id`, `region`, `policy_profile` |
| `tenant_accounts` | `id`, `provider_id`, `external_id` (account, subscription or project id), `connection_id`, `status`, `verified_at` |
| `state_backends` | `id`, `environment_id`, `account_id`, `strategy`, `config` (bucket, table, workspace id; no secrets), `status`, `verified_at` |
| `governance_profiles` | `environment_id`, `required_approvals`, `windows`, `freeze_active`, `require_ticket`, `ticket_system`, `drift_schedule`, `require_predecessor_applied` |
| `promotion_paths` | `project_id`, `ordered_environment_ids` |
| `change_requests` | `id`, `environment_id`, `kind` (standard, break_glass), `blueprint_version`, `plan_run_id`, `ticket_ref`, `state`, `reason`, `evidence_ref`, `evidence_checksum` |
| `review_tasks` | `id`, `change_request_id`, `assignee`, `state` |
| `access_requests` | `id`, `platform_id`, `access_mode`, `scope` (JSON), `justification`, `duration`, `requested_by`, `state`, `policy_results`, `decided_at` |
| `access_request_approvals` | `request_id`, `approver`, `kind` (tenant_approver, data_owner), `decision`, `comment` |
| `access_grants` | `id`, `request_id`, `platform_id`, `granted_mode`, `granted_scope`, `statements_ref`, `expires_at`, `next_review_at`, `state`, `resource_id` |
| `connector_plugins` | `id`, `platform_id`, `version`, `manifest`, `signature_valid`, `installed_at` |
| `integrations` | `id`, `kind` (servicenow, jira, ci_*), `config` (instance URL, field and state mappings), `secret_ref` |
| `implementation_packages` | `id`, `change_request_id`, `version`, `content` (JSON), `checksum`, `ticket_ref` |
| `delivery_events` (mirrored in DataObs) | `id`, `source`, `project_id`, `environment_id`, `kind`, `status`, `commit`, `started_at`, `ended_at`, `payload_ref` |
| `security_findings` (mirrored in DataObs) | `id`, `source_tool`, `severity`, `rule`, `project_id`, `environment_id`, `status`, `first_seen`, `gate_result` |
| `slos` | `id`, `resource_id`, `target`, `window`, `indicator`, `elastic_ref` |
| `alert_groups` | `id`, `fingerprint`, `incident_id`, `alert_count`, `first_at`, `last_at`, `suppressed_count` |
| `oncall_schedules` | `id`, `rotation`, `escalation`, `business_hours` |
| `standing_approvals` | `id`, `scope`, `risk_ceiling`, `expires_at`, `max_uses`, `uses`, `created_by` |
| `runbooks` | `id`, `symptom`, `action` (blueprint patch or worker action), `preconditions`, `verification` |
| `handover_reports` | `id`, `period_start`, `period_end`, `content`, `created_at` |
| `drift_findings` | `id`, `environment_id`, `run_id`, `summary`, `detected_at`, `incident_id` |
| `connections` | `id`, `provider_id`, `secret_ref` (JSON: backend, name, scope), `metadata`, `status`, `verified_at` |
| `blueprints` | `id`, `project_id`, `environment_id`, `version`, `components` (JSON), `constraints`, `status`; unique `(environment_id, version)`; rows never updated |
| `deployment_runs` | `id`, `action` (plan, apply, destroy), `blueprint_id`, `blueprint_version`, `plan_run_id`, `status`, `attempts`, `incident_id`, `requested_by`, `outputs` (redacted), timestamps |
| `approvals` | `id`, `run_id`, `type` (apply, destroy), `decision`, `approver`, `comment`, `decided_at` |
| `policy_results` | `run_id`, `rule_id`, `severity`, `passed`, `message`, `remediation` |
| `policies` | `id`, `scope` (default or tenant), `rule` (rego or declarative), `severity` |
| `run_logs` | `run_id`, `seq`, `ts`, `level`, `message` (redacted) |
| `jobs` | `id`, `run_id`, `status`, `worker_id`, `heartbeat_at`, `attempts`, `cancel_requested` |
| `platform_resources` | `id`, `environment_id`, `component_type`, `provider_id`, `external_id`, `managed` (provisioned or registered), `dataobs_ref` |
| `incidents` | `id`, `resource_id`, `severity`, `title`, `state`, `opened_at`, `cleared_at`, `source_ref` |
| `remediations` | `id`, `incident_id`, `blueprint_diff`, `impact`, `risk`, `run_id`, `outcome` |
| `agent_tasks` | `id`, `agent_type`, `input_summary`, `output_summary`, `status` |
| `audit_events` | `id`, `seq`, `actor_type`, `actor_id`, `action`, `resource_type`, `resource_id`, `ts`, `metadata`, `prev_hash`, `hash` |
| `usage_records` | `id`, `kind`, `quantity`, `resource_id`, `ts` |
| `quotas` | `tenant_id`, `name`, `limit` |
| `notification_channels` | `id`, `kind`, `secret_ref`, `config` |

Key types:

```python
class HealthStatus(BaseModel):
    state: Literal["healthy", "degraded", "unhealthy", "unknown"]
    evidence: list[Evidence]     # source, observed_at, metric, value

class RemediationAction(BaseModel):
    id: str; incident_id: str; summary: str
    blueprint_diff: dict; impact: str; risk: Literal["low","medium","high"]

class AuditEvent(BaseModel):
    tenant_id: str; actor_type: Literal["user","agent","system"]; actor_id: str
    action: str; resource_type: str; resource_id: str; ts: datetime; metadata: dict
```

DataObs conventions: indices `dataobs-{tenant_id}-*`, resource attributes `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component`. Tenant ids are UUIDs and never user-controlled strings in index names.

## Error Handling

| Condition | Response |
|---|---|
| Missing, expired or invalid credential | 401, no detail about which check failed |
| Role lacks permission | 403 with the missing permission name |
| Tenant id mismatch in request | 403 |
| Resource of another tenant | 404, identical body to a missing resource |
| Suspended tenant write | 403 `tenant_suspended` |
| Unsupported component or mode for provider | 422 naming component and provider |
| Blueprint validation errors | 422 with the full list of errors |
| Governance gate unmet | 409 `governance_blocked` with the list of unmet conditions (predecessor, approvals, window, freeze, ticket) |
| Run account differs from environment account | 422 `account_mismatch` |
| State backend unreachable, inactive or locked | Run fails before any change with `state_backend_unavailable` |
| Ticket system unreachable | Apply blocked with `ticket_unverified`; break-glass still allowed with admin approval |
| ServiceNow ticket cancelled, closed, not approved, or window expired | 409 `ticket_invalid` with the observed state and window |
| Delivery webhook signature invalid | 401 and a security audit event |
| Scanner file in unsupported format | 422 naming the supported formats; nothing imported |
| Runbook not covered by an unexpired standing approval | Not executed; incident escalated to on-call |
| Standing approval requested for an environment that prohibits it | 409 `standing_approval_prohibited` |
| Access request approved by fewer than the required approvers | 409 `approvals_incomplete`; no grant is created |
| Write access requested for production external platform without permission | 409 `external_write_prohibited` |
| Connector admin credential unresolvable or lacking privilege | Grant job fails with `connector_unavailable`; request returns to Approved for retry |
| Plugin signature invalid or manifest disallowed | 422 `plugin_rejected` naming the failed check |
| Elasticsearch older than 9.6 | Observability status `unsupported_version`; dependent SRE features disabled |
| Blocking policy failure on approve | 409 with rule ids and remediation messages |
| Apply without matching approval, version mismatch, wrong approval type | 409 `approval_required` or `plan_stale` |
| Quota exceeded | 429 `quota_exceeded` with the quota name |
| Secret unresolvable | Job fails with `secret_unavailable` and the reference name only, never the value |
| Retryable job error | Retry with backoff up to `max_attempts`, then `failed` |
| Worker crash | Stale heartbeat, job marked `interrupted`; plan requeued, apply set to `needs_review` |
| DataObs unreachable | Gateway returns `observability_status=degraded`; deployment unaffected; UI shows a banner and `unknown` health |
| LLM provider failure | Deterministic fallback; response flags `fallback=true` |
| Webhook signature invalid | 401 and an audit event of type `security` |

All error bodies are redacted through the central `Redactor` before they leave the process.

## Testing Strategy

Dual approach: example-based tests for flows and integrations, property-based tests (Hypothesis, minimum 100 examples per property) for the invariants below. Each property test carries a tag comment: `Feature: dpe-multitenant-platform, Property N: <text>`.

| Level | Scope | Tooling |
|---|---|---|
| Unit | Pure functions: apply guard, health derivation, query scoping, redactor, path keys, quota checks | pytest, Hypothesis |
| API | Route behavior with `InMemoryRepository` and `PostgresRepository` (CI service container) | FastAPI TestClient |
| Contract | Provider conformance suite over every registered adapter; OpenAPI schema diff | pytest, `terraform validate`, `terraform show -json` on mock plans |
| Integration | Worker with fake runner, retries, cancel, restart recovery; DataObs gateway against Elasticsearch container; OIDC with a test issuer | docker compose in CI |
| Frontend | Component and route tests, role rendering, accessibility checks (axe) | Vitest, Testing Library |
| End to end | Plan, approve, apply on a mocked provider; incident to remediation flow | Playwright with mock backends |
| IaC | `terraform fmt`, `validate`, tfsec or checkov, tag presence | CI |
| Smoke and docs | Helm lint and template, image build tags, CODEOWNERS and `.kiro` asset presence | CI scripts |

Not suited to property tests, covered by other strategies: UI rendering and accessibility (component tests, axe), IaC resources (validate and policy scanners), Helm and image packaging (lint and smoke), OIDC and cloud federation (integration), Kiro assets and CI configuration (file checks).

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of the system, essentially a formal statement about what the system should do.*

### Property 1: Cross-tenant isolation of reads

*For any* two distinct tenants A and B, any tenant-scoped resource type, and any resource owned by A, a get request by B returns a response indistinguishable from a request for a non-existent id, and a list request by B contains no resource owned by A. This holds for audit events, usage records, connections and incidents.

**Validates: Requirements 1.4, 3.6, 4.8, 14.5, 22.12**

### Property 2: Tenant context comes only from the credential

*For any* valid credential belonging to tenant T and any request, the resolved Tenant_Context has tenant T, and any request that carries a tenant identifier different from T is rejected.

**Validates: Requirements 1.2, 1.7**

### Property 3: Suspended tenants cannot write

*For any* write operation (create, update, plan, apply, destroy, approve) by any user of a suspended tenant, the request is rejected and no state changes.

**Validates: Requirements 1.8**

### Property 4: Work and state locations are injective per tenant, project, environment

*For any* two distinct (tenant, project, environment) triples, the derived working directory and State_Backend state key are different, and neither is a prefix of the other.

**Validates: Requirements 1.5, 1.6**

### Property 5: Role permissions and separation of duties

*For any* role and any route, access is granted if and only if the role-permission matrix allows it; in particular, only approver and admin roles can approve, and when separation of duties is enabled, an approval by the user who requested the run is rejected.

**Validates: Requirements 2.2, 2.3, 2.4**

### Property 6: Invalid credentials are rejected

*For any* missing, malformed, expired or unknown credential, the request is rejected with an authentication error and no tenant data is returned.

**Validates: Requirements 2.5**

### Property 7: Identity provider group mapping

*For any* set of identity provider group claims and any tenant group-to-role mapping, the resulting role is the highest-privilege role among mapped groups, and a user with no mapped group receives no access.

**Validates: Requirements 2.6**

### Property 8: Persistence round trip

*For any* valid Workspace, Project, Environment, Blueprint, Deployment_Run, Approval or Cloud_Connection, saving it and then loading it by id as the same tenant returns an equal entity.

**Validates: Requirements 3.1**

### Property 9: Every mutation is audited

*For any* mutating operation by a user, agent or system actor, exactly one Audit_Event is appended containing the actor, action, resource, tenant and timestamp, and the audit hash chain stays valid.

**Validates: Requirements 3.3, 10.2, 20.13**

### Property 10: Terminal runs are immutable

*For any* Deployment_Run in a terminal status and any update, the update is rejected and the stored run is unchanged.

**Validates: Requirements 3.5**

### Property 11: Secrets never leave the system

*For any* secret value resolved during a job or supplied in a payload, the value does not appear in API responses, logs, error messages, Audit_Events, agent inputs and outputs, LLM prompts, notifications, or redacted run outputs; and a Cloud_Connection payload containing a raw secret field is rejected or stored without it.

**Validates: Requirements 4.1, 4.4, 4.6, 8.9, 10.3, 10.4, 13.7, 19.2, 22.10**

### Property 12: Secret resolution is bound to tenant and mode

*For any* Secret_Reference scoped to tenant A, resolution with a Tenant_Context of tenant B fails; and for any reference of type `value_from_env`, resolution succeeds only in local development mode.

**Validates: Requirements 4.5, 4.7**

### Property 13: Provider resolution and capability checking

*For any* registered provider id and Component, the resolved adapter is the one registered for that id; and *for any* Blueprint that contains a Component or mode the adapter does not declare, validation fails with an error that names both the Component and the provider. Registering then getting an adapter returns the same adapter.

**Validates: Requirements 5.4, 5.6, 6.1**

### Property 14: Resource tagging

*For any* tenant, project and environment identifiers and any Blueprint, the rendered artifacts of every adapter include the tags `dpe_tenant`, `dpe_project` and `dpe_environment` with exactly those values on every taggable resource.

**Validates: Requirements 5.8**

### Property 15: Blueprint validation reports all errors

*For any* valid Blueprint and any set of k independent injected faults, validation returns at least k errors, one for each injected fault.

**Validates: Requirements 7.1**

### Property 16: Blueprint versions are append-only

*For any* sequence of Blueprint saves, version numbers strictly increase by one, and every earlier version remains unchanged and retrievable.

**Validates: Requirements 7.2**

### Property 17: Policy gating of approval

*For any* Deployment_Run, approval succeeds only if policies were evaluated for that run and no blocking-severity policy failed; the results are a superset of the default-policy results when tenant policies exist; and each failure includes a rule id and a remediation message.

**Validates: Requirements 7.3, 7.4, 7.5, 7.6**

### Property 18: Apply guard

*For any* apply, destroy or remediation request and any approval state, the request is accepted if and only if an approval exists, is approved, has the type matching the action, references the plan being executed, and the plan's Blueprint version equals the version being applied.

**Validates: Requirements 8.2, 8.3, 8.10, 13.4, 17.3**

### Property 19: Retry bound

*For any* configured limit N and any sequence of job outcomes, the number of attempts never exceeds N + 1, non-retryable errors are never retried, and a success ends the retries.

**Validates: Requirements 8.6**

### Property 20: Run logs round trip

*For any* sequence of log records written for a run, reading the logs returns them in the same order with the same content (after redaction).

**Validates: Requirements 8.7**

### Property 21: Agents cannot apply

*For any* registered agent, its declared permissions are a subset of read, generate and validate, and no agent invocation results in an apply or destroy run.

**Validates: Requirements 8.8, 10.6**

### Property 22: Collector configuration is tenant-bound

*For any* tenant, project, environment and component identifiers, the rendered collector configuration targets that tenant's backend and sets resource attributes with exactly those identifiers, and contains no identifiers of any other tenant.

**Validates: Requirements 9.1**

### Property 23: Gateway queries are tenant-scoped

*For any* caller-supplied filter, time range and Tenant_Context, the query sent to Elasticsearch contains the tenant filter for that tenant, targets only that tenant's index pattern, and no caller-supplied input can remove or override that filter.

**Validates: Requirements 1.9, 9.8, 19.10, 20.15**

### Property 24: Health derivation never invents health

*For any* set of observations and current time, if there are no observations or all are older than the staleness window the derived state is `unknown`; and every derived state other than `unknown` carries evidence listing source and observation time.

**Validates: Requirements 12.5, 12.8, 19.11**

### Property 25: Analysis and remediation outputs are grounded

*For any* Incident and failed Deployment_Run, each probable cause returned by analysis references at least one evidence item, each remediation suggestion references the failing step, and each Remediation_Action includes impact and risk.

**Validates: Requirements 10.7, 12.7, 13.2**

### Property 26: Governance gate completeness

*For any* change request, governance profile and current time, the gate returns the exact set of unmet conditions: predecessor not applied with the same Blueprint version, fewer than N distinct approvers, outside every change window, active freeze, and missing or invalid ticket where one is required. Apply is allowed if and only if that set is empty, or the request is a valid break-glass request. Approvals by the same user count once.

**Validates: Requirements 18.3, 18.5, 18.6, 18.7, 18.8**

### Property 27: Break-glass requirements

*For any* break-glass request, it is accepted only if it has a non-empty reason and an approval by an admin, and acceptance creates a post-change review task and an Audit_Event of type break_glass.

**Validates: Requirements 18.9, 18.10**

### Property 28: Production approval floor

*For any* tenant-defined Governance_Profile applied to a production Environment, the effective number of required approvals is at least one, and an Environment without a profile gets the tenant default.

**Validates: Requirements 18.14**

### Property 29: Evidence bundle integrity

*For any* terminal Change_Request, the stored evidence bundle contains the plan, policy results, approvals, cost estimate and logs, and recomputing its checksum after export matches the stored checksum.

**Validates: Requirements 18.11**

### Property 30: Account and backend binding

*For any* Deployment_Run, it is accepted only if its Tenant_Account equals the account bound to the target Environment, the State_Backend of that Environment is active, and the credentials issued to the job are for that account alone; an Environment has at most one account and one backend.

**Validates: Requirements 17.2, 17.9, 17.10, 17.11**

### Property 31: State backend activation and mode restriction

*For any* set of access, lock and encryption check results, a State_Backend becomes active if and only if all three pass; and platform-managed storage is accepted only in local development mode or for proof-of-concept Tenants.

**Validates: Requirements 17.6, 17.7**

### Property 32: Quota enforcement

*For any* quota limit L and any sequence of create requests by one tenant, requests beyond L are rejected with an error that names the quota, requests within L are accepted, and other tenants' counts are unaffected.

**Validates: Requirements 14.1, 14.2**

### Property 33: ServiceNow ticket gate

*For any* ticket state, planned window, referenced change request id and current time, an apply to a production Environment with the ServiceNow_Integration configured is accepted only if the ticket is in an approved or scheduled state, the current time is inside the planned window, and the ticket references that Change_Request. Cancelled, closed and unapproved tickets are always rejected.

**Validates: Requirements 18.15, 18.16, 18.20**

### Property 34: Implementation package completeness and round trip

*For any* Change_Request, the generated Implementation_Package contains the Blueprint diff, plan summary, implementation steps, rollback plan, test evidence, risk summary and cost estimate; and serializing it to the import format and parsing it back yields an equal package.

**Validates: Requirements 18.17, 18.19**

### Property 35: DORA metrics are consistent with events

*For any* set of delivery events and time range, the change failure rate is between 0 and 1 and equals failed changes divided by total changes, deployment frequency equals the number of successful production deployments in range divided by the range length, and an empty set yields the no-data result and not zero.

**Validates: Requirements 19.5, 19.11**

### Property 36: Delivery correlation window

*For any* Incident and set of delivery events or runs, an event is returned as a possible cause if and only if it is on the same Platform_Resource and finished within the correlation window before the Incident opened.

**Validates: Requirements 19.8**

### Property 37: Webhook signature verification

*For any* payload and signing key, a webhook is accepted if and only if its signature equals the HMAC of the payload under the tenant's key; any change to the payload or the signature causes rejection and a security Audit_Event.

**Validates: Requirements 19.12**

### Property 38: SLO calculations

*For any* SLO target, window and sequence of good and bad events, attainment is good divided by total, the remaining error budget is within 0 and 1 or clearly marked as exhausted, the burn rate is the observed error rate divided by the allowed error rate, and an alert is raised if and only if the burn rate exceeds the threshold.

**Validates: Requirements 20.2, 20.3**

### Property 39: Alert grouping conserves alerts

*For any* stream of alerts, alerts with the same fingerprint inside the grouping window form exactly one Incident, the sum of alert counts across groups plus suppressed alerts equals the number of input alerts, and an alert is suppressed only when it falls inside an approved change window for an affected resource and carries a recorded reason. The deduplication ratio equals one minus incidents over alerts.

**Validates: Requirements 20.5, 20.6, 20.7**

### Property 40: Standing approval scope

*For any* runbook action, standing approval set, Governance_Profile and current time, the action is executed if and only if some standing approval covers its environment, resource type and runbook, is unexpired, has uses remaining, has a risk ceiling at or above the action risk, and the environment's profile allows standing approvals; otherwise it is not executed and the Incident is escalated.

**Validates: Requirements 20.9, 20.10, 20.11**

### Property 41: Handover report completeness

*For any* Night_Shift period and set of Incidents handled in that period, the handover report lists every Incident handled, every action taken, every open Incident and every pending decision, and no Incident from outside the period.

**Validates: Requirements 20.12**

### Property 42: On-call resolution

*For any* schedule that covers a time t, resolving the on-call user for t returns exactly one primary user, and the escalation order lists all other configured users.

**Validates: Requirements 20.14**

### Property 43: Access grants are approved and bounded

*For any* Access_Request, approval set and Connector, a grant is created if and only if every required approval (tenant approver, and data owner when defined) is present and none rejected; and every permission in the resulting grant plan is within the approved Access_Mode and Access_Scope, so a read request never yields a write privilege and no object outside the scope is included. Rejected requests create no permission.

**Validates: Requirements 22.5, 22.6, 22.8, 22.13**

### Property 44: Access grant lifecycle

*For any* Access_Grant, revoking or expiring it leaves none of the permissions the grant created, applying then revoking returns the platform to its prior permission set, a grant whose review is not completed by the end of the grace period is revoked, and write mode on a production external platform is accepted only when the Governance_Profile permits it.

**Validates: Requirements 22.9, 22.14, 22.15**

### Property 45: Plugin manifest and signature validation

*For any* plugin manifest and trusted key set, the plugin is accepted if and only if the manifest conforms to the Connector_Contract schema, declares only allowed permissions, and carries a signature that verifies against a trusted key; any modification of the manifest or package causes rejection.

**Validates: Requirements 22.17, 22.18**

### Property 46: Connector registry round trip

*For any* registered Connector, getting it by platform identifier returns the same Connector, and the catalog lists exactly the registered Connectors.

**Validates: Requirements 22.1, 22.20**

### Property 47: Elasticsearch version gate

*For any* Elasticsearch version string, the version is supported if and only if it is 9.6.0 or later, and an unsupported version disables the SRE features that depend on 9.6.

**Validates: Requirements 20.16, 20.17**

### Property 48: Copyright notice in generated documents

*For any* generated Implementation_Package, evidence bundle or handover report, the output contains the KJC InfoTech copyright notice.

**Validates: Requirements 23.7**

### Property 49: Local roles never reach another realm's identities
*For any* set of role mappings that includes the identity-bound mappings of local users, and *for any* identity verified by an oidc or jwt realm whose subject, user name and email copy those of a local user, the role the identity receives is the same as without the local users' mappings: it depends only on the identity's realm, subject and claims.
**Validates: Requirements 2.9, 2.10**

### Property 50: MFA policy

*For any* Tenant MFA policy and *for any* user, the token issuance requires MFA if and only if the user is a platform operator, the user has enrolled MFA, or one of the user's Roles is in the policy's required Roles.

**Validates: Requirements 2.13, 2.20**

### Property 51: Role scope bounds access

*For any* set of Roles and Role_Grants, a user can obtain a token for a Tenant if and only if some granted Role's scope covers that Tenant, the token's permissions are exactly the union of the permissions of those Roles, and a Tenant administrator can never create a Role whose scope includes another Tenant.

**Validates: Requirements 2.2, 2.18, 2.19**

### Property 52: Network isolation

*For any* generated network plan, no resource in the Isolated_VPC has a public address or a route to an internet gateway, the Routable_VPC holds only allowed resource types, and the two CIDRs never overlap.

**Validates: Requirements 26.4, 27.1, 27.2, 27.7**

### Property 53: Capability resolution

*For any* provider and *for any* selection of catalog entries, the resolved Blueprint contains exactly the selected entries the provider implements, an empty selection resolves to the Baseline_Platform, and an entry the provider does not implement is rejected with its name.

**Validates: Requirements 26.5, 26.6, 28.4, 28.5**

### Property 54: Telemetry profile completeness

*For any* planned Blueprint, every selected service has exactly one Telemetry_Profile, every profile targets only the Tenant's index pattern, and no profile contains a raw credential.

**Validates: Requirements 29.1, 29.3, 29.5**

### Property 55: Marketplace manifest verification

*For any* manifest, installation is accepted if and only if the manifest is valid and its signature verifies against a trusted key.

**Validates: Requirements 30.2**

