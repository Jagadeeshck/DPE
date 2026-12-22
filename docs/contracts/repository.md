# Repository Contract

- **Version:** 1.3.0
- **Producer:** WS2 (`src/dpe_store/`, `migrations/`)
- **Consumers:** WS1, WS3, WS7, WS8, WS11
- **Requirements:** 1.3, 1.4, 3, 14

## Interface

```python
class Repository(Protocol):
    def for_tenant(self, ctx: TenantContext) -> "TenantRepository": ...

class TenantRepository(Protocol):
    projects: ProjectRepo; environments: EnvironmentRepo; blueprints: BlueprintRepo
    runs: RunRepo; approvals: ApprovalRepo; connections: ConnectionRepo
    audit: AuditRepo; incidents: IncidentRepo; usage: UsageRepo; quotas: QuotaRepo
```

Further repositories (accounts, state backends, governance profiles, change requests, access requests and grants, integrations, SLOs, standing approvals, handover reports, drift findings, jobs, run logs, platform resources) follow the same shape and are added as minor versions of this contract.

Added in 1.1.0 (additive):

```python
class Repository(Protocol):
    platform: PlatformRepository            # tenants, users, memberships; platform admin and authenticators only
    def for_tenant(self, ctx: TenantContext) -> TenantRepository: ...

class TenantRepository(Protocol):
    ctx: TenantContext
    workspaces: WorkspaceRepo; accounts: AccountRepo   # in addition to the 1.0.0 attributes
```

Added in 1.2.0 (additive):
```python
class TenantRepository(Protocol):
    agent_tasks: AgentTaskRepo               # in addition to the 1.1.0 attributes
class AgentTaskRepo(Protocol):
    def create(self, agent_type: str, input: dict) -> AgentTaskRecord: ...
    def get(self, task_id: str) -> AgentTaskRecord | None: ...
    def list(self, agent_type: str | None = None) -> list[AgentTaskRecord]: ...
    def update(self, task_id: str, **changes) -> AgentTaskRecord | None: ...   # status, output, fallback, error, completed_at
```
`AgentTaskRecord` carries `tenant_id`, `agent_type`, `input`, `status` (`pending`, `succeeded`, `failed`), `output`, `fallback`, `error`, `created_at` and `completed_at`. `input` and `output` hold redacted data only. Unknown keys in `update` raise `ValueError`. Table `agent_tasks` (migration 0003) has `tenant_id NOT NULL`, an index on it, forced RLS, and SELECT, INSERT and UPDATE grants for the application role.

Added in 1.3.0 (additive):
```python
class QuotaExceededError(StoreError):   # attributes: name, limit; message "quota {name} exceeded (limit {limit})"
class WorkspaceRepo(Protocol):
    def update(self, workspace_id: str, **changes) -> Workspace | None: ...     # name, description
    def delete(self, workspace_id: str) -> bool: ...
class EnvironmentRepo(Protocol):
    def update(self, environment_id: str, **changes) -> Environment | None: ... # name, type, region
    def delete(self, environment_id: str) -> bool: ...
# keyword-only enforce_quota: bool = False on ProjectRepo.create, EnvironmentRepo.create and RunRepo.create
```
`update` and `delete` follow `ProjectRepo`: unknown keys raise `ValueError`, a missing or other-tenant id returns `None` or `False`, and each mutation appends `workspace.updated|deleted` or `environment.updated|deleted` (updates carry `{"fields": [...]}`). Renaming an environment to a name already used in its project raises `ConflictError`. Deleting a workspace that still has projects, or an environment that still has blueprints or runs, raises `ConflictError`. Both backends check these rules before the write, so PostgreSQL never surfaces a raw foreign key error.

With `enforce_quota=True` a create reads the tenant's quota (`projects`, `environments` or `concurrent_runs`) before any other check, inside the same lock (memory) or transaction holding the per-tenant advisory lock (PostgreSQL), and raises `QuotaExceededError` when the current count is at or above the limit. Counts are all projects, all environments, and runs with status `queued` or `running`. No quota row means unlimited. Migration 0004 grants `dpe_app` UPDATE and DELETE on `workspaces` and DELETE on `environments`.

Reference code: `src/dpe_store/protocol.py` (signatures) and `src/dpe_store/memory.py` (`InMemoryRepository`).
Mutations append their own audit event inside the repository, with actor taken from `ctx` (`ctx.actor_type`,
`ctx.user_id`), so callers must not append a second event for the same mutation. The one exception is `agent_tasks`: its mutations append no audit event, because `AgentService` appends `agent.run.started`, `agent.run.completed` or `agent.run.failed` for the same resource id (agent-protocol.md invariant 5), and a second event per mutation would duplicate them. Writes by a suspended tenant
raise `TenantSuspendedError`; `audit.append` is still allowed so rejected attempts can be recorded.

Implementations: `PostgresRepository` and `InMemoryRepository`. Both MUST pass the same repository test suite.
`PostgresRepository` raises `UnknownTenantError` (a `StoreError`) for a context whose tenant does not exist. `InMemoryRepository` does not check that the tenant exists.
`PostgresRepository` uses the pg8000 driver through SQLAlchemy; a plain `postgresql://` URL selects it.

`TenantContext` is defined in `tenancy.md`.

## Invariants

1. Every row of every tenant-scoped table carries `tenant_id`. Every query made through `TenantRepository` filters by `ctx.tenant_id`.
2. `PostgresRepository` opens a transaction and runs `SET LOCAL app.tenant_id = :id`. RLS policies `USING (tenant_id = current_setting('app.tenant_id'))` are a second layer under the repository filters. RLS is also enabled and forced on `tenants`: the application role reads only its own tenant row, and the platform role reads all rows.
3. Getting a record owned by another tenant returns `None`. The result is identical to a missing id. List calls never include another tenant's rows.
4. Tenant ids are UUIDs generated by the platform. They never come from user-controlled strings in keys, paths or index names.
5. `AuditRepo` exposes `append` and `list` only. The database role used by the API has no UPDATE or DELETE on `audit_events`, and database triggers reject UPDATE, DELETE and TRUNCATE on `audit_events` for every role, including the table owner.
6. Audit events are hash chained per tenant: `hash = H(prev_hash || canonical(event))`, `seq` increases by one per tenant. A verifier function reports the first broken link.
7. Blueprint rows are never updated. `(environment_id, version)` is unique. A change creates a new version.
8. Run state transitions follow the deployment lifecycle in the design. An invalid transition raises and changes nothing.
9. Quota enforcement is atomic with the create it guards in both backends (`enforce_quota=True`). Usage writes happen in the same transaction as the operation they account for.
10. Secrets are never stored. Columns hold `SecretRef` JSON (backend, name, scope) only.
11. Migrations are forward only in production. Down scripts exist for tests and local use only and must never run against a database that holds audit data. Each migration states whether it is backward compatible with the previous application version.

## Test suite

`tests/repository/` runs against both implementations, including a cross-tenant isolation property (design Property 1) and the audit append-only check.

## Change rules

See `README.md` common rules. Additionally:

- A new table or repository attribute is minor.
- Any schema change that is not backward compatible with the previous release needs a major version and a two-step migration (expand, then contract).
- Only WS2 edits `migrations/`. Other workstreams request schema changes through a contract PR.

## Change log

- 1.0.0: initial version.
- 1.1.0: add `platform`, `workspaces`, `accounts`; repository-side auditing of mutations.
- 1.1.1: clarifications only. Append-only audit is also enforced against the table owner, RLS covers `tenants`, down scripts are test-only, `UnknownTenantError` for unknown tenants on PostgreSQL, driver is pg8000.
- 1.2.0: add `agent_tasks` (`AgentTaskRepo`, migration 0003). Its mutations append no audit event of their own; the agent layer appends the `agent.run.*` events.
- 1.3.0: add `QuotaExceededError` and `enforce_quota` on the project, environment and run creates; add `update` and `delete` to `WorkspaceRepo` and `EnvironmentRepo` (migration 0004).
