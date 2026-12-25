# Repository Contract

- **Version:** 1.11.0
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

Added in 1.4.0 (additive, migration 0005):
```python
class TenantRepository(Protocol):
    state_backends: StateBackendRepo; run_logs: RunLogRepo   # in addition to the 1.3.0 attributes
class StateBackendRepo(Protocol):
    def create(self, environment_id: str, strategy: StateBackendStrategy, config: dict | None = None) -> StateBackendRecord | None: ...
    def get(self, backend_id: str) -> StateBackendRecord | None: ...
    def get_for_environment(self, environment_id: str) -> StateBackendRecord | None: ...
    def list(self) -> list[StateBackendRecord]: ...
    def set_status(self, backend_id: str, status: StateBackendStatus, verified_at: datetime | None = None) -> StateBackendRecord | None: ...
class RunLogRepo(Protocol):
    def append(self, run_id: str, level: str, message: str, fields: dict | None = None) -> RunLogRecord | None: ...
    def list(self, run_id: str, after_seq: int = 0, limit: int | None = None) -> list[RunLogRecord]: ...   # ordered by seq
```
`StateBackendRecord` carries `tenant_id`, `environment_id`, `account_id`, `strategy` (`tenant_account`, `tfc_workspace`, `platform_managed`), `config`, `status` (`pending`, `active`, `failed`), `verified_at` and `created_at`. `create` copies `account_id` from the environment's bound account. It returns `None` for a missing or other-tenant environment, raises `ConflictError` when the environment has no bound account or already has a backend (one backend per environment, unique `environment_id`), and raises `ValueError` when `config` contains a key that `redact_sensitive_mapping` would redact (state-backend.md invariant 4). `set_status` to `active` sets `verified_at` to now unless `verified_at` is given. Both mutations append `state_backend.created` and `state_backend.status_changed` audit events.
`RunLogRecord` carries `tenant_id`, `run_id`, `seq` (starts at 1, +1 per run, assigned under a lock on the run id), `level` (`debug`, `info`, `warning`, `error`), `message`, `fields` and `created_at`. The caller redacts before appending. `run_logs` is append-only: `append` writes no audit event, is allowed for a suspended tenant (a worker still logs the end of a run), and returns `None` for a missing or other-tenant run. `list` returns an empty list for those runs.
Migration 0005 also creates the `jobs` table (queue state: `run_id`, `action`, `account_id`, `status`, `worker_id`, `heartbeat_at`, `attempts`, `max_attempts`, `next_attempt_at`, `cancel_requested`, `last_error`, `requested_by`, `requested_role`). It has no repository in `TenantRepository`: only the queue classes in `src/dpe_worker/` read and write it. It has `tenant_id NOT NULL`, forced RLS and the tenant isolation policy, SELECT, INSERT and UPDATE grants for `dpe_app` (enqueue runs as the tenant), and a `platform_access` policy with SELECT and UPDATE grants for `dpe_platform`, so a worker can claim jobs across tenants. Grants on the other new tables for `dpe_app`: `state_backends` SELECT, INSERT, UPDATE; `run_logs` SELECT, INSERT.
Added in 1.5.0 (additive, migration 0006):
```python
class TenantRepository(Protocol):
    remediations: RemediationRepo; notification_channels: NotificationChannelRepo
    dataobs_registrations: DataObsRegistrationRepo; connector_integrations: ConnectorIntegrationRepo
    access_requests: AccessRequestRepo; access_grants: AccessGrantRepo
    platform_resources: PlatformResourceRepo; connector_plugins: ConnectorPluginRepo
class PlatformRepository(Protocol):
    dataobs_registrations: PlatformDataObsRegistrationRepo    # get(registration_id) -> DataObsRegistration | None
class IncidentRepo(Protocol):
    def create(self, severity, title, resource_id=None, source_ref=None, environment_id=None) -> Incident: ...
# IncidentState gains `cleared`; Incident gains `environment_id: str | None`.
```
Signatures live in `src/dpe_store/protocol_ext.py`, records in `src/dpe_store/models_ext.py`.
- `remediations`: `create(incident_id, action_id, environment_id, base_blueprint_version, summary, blueprint_diff, impact, risk)` returns `None` for an incident of another tenant. `mark_selected(id, run_id, blueprint_id)` moves `proposed` to `selected` once (a second call raises `InvalidTransitionError`) and returns `None` when the run or blueprint is not the tenant's. `set_outcome(id, "cleared" | "not_cleared")` needs a selected remediation.
- `notification_channels`: `create`, `get`, `list`, `delete`. `dataobs_registrations.set(secret_ref)` upserts one registration per tenant and keeps its id. `connector_integrations.put(platform_id, admin_ref, config)` upserts per `(tenant, platform)`. Every `SecretRef` must carry the context's tenant as `scope`, otherwise `StoreError`.
- `PlatformRepository.dataobs_registrations.get(registration_id)` is the only cross-tenant read added here. It lets the webhook find the tenant from a registration id. PostgreSQL uses the `dpe_platform` role and the select-only policy `platform_access`.
- `access_requests`: states `submitted`, `policy_checked`, `pending_approval`, `approved`, `rejected`, `granting`, `active`, `failed`, `review_due`, `expired`, `revoked`. `ACCESS_REQUEST_TRANSITIONS` lists the allowed moves (`granting` may return to `approved`); any other move raises `InvalidTransitionError`. `add_approval(id, kind, decision, comment)` is allowed only in `pending_approval`, takes the approver from the context and raises `ConflictError` for a second approval of the same kind (`tenant_approver`, `data_owner`). Approvals are stored with the request.
- `access_grants`: one grant per request (`ConflictError` otherwise), states `active`, `review_due`, `expired`, `revoked` (`ACCESS_GRANT_TRANSITIONS`). `set_state(id, state, **fields)` accepts `next_review_at`, `review_deadline`, `last_reviewed_at`, `revoked_at`; other keys raise `ValueError`.
- `platform_resources.register(...)` is idempotent for an active resource with the same `(component_type, provider_id, external_id)` and appends no event when it returns the existing one. `retire(id)` marks it `retired`. `connector_plugins.record(...)` returns the existing row for the same `(plugin_id, version)` without an event.
- Audit actions written by the repositories: `remediation.proposed|selected|outcome_recorded`, `notification_channel.created|deleted`, `dataobs_registration.set`, `connector_integration.set`, `access_request.submitted|state_changed|approval_recorded`, `access_grant.created|state_changed`, `platform_resource.registered|retired`, `connector_plugin.installed`. Metadata never holds a `SecretRef`, comment or statement text.
- Migration 0006 adds the eight tables with `tenant_id NOT NULL`, an index, forced RLS and `tenant_isolation`, and `incidents.environment_id` (nullable text, no foreign key). `dpe_app` gets SELECT, INSERT and UPDATE (`connector_plugins`: SELECT and INSERT; `notification_channels` also DELETE). Backward compatible with 1.4.0: yes.
Reference code: `src/dpe_store/protocol.py` (signatures) and `src/dpe_store/memory.py` (`InMemoryRepository`).
Mutations append their own audit event inside the repository, with actor taken from `ctx` (`ctx.actor_type`,
`ctx.user_id`), so callers must not append a second event for the same mutation. The one exception is `agent_tasks`: its mutations append no audit event, because `AgentService` appends `agent.run.started`, `agent.run.completed` or `agent.run.failed` for the same resource id (agent-protocol.md invariant 5), and a second event per mutation would duplicate them. Writes by a suspended tenant
raise `TenantSuspendedError`; `audit.append` is still allowed so rejected attempts can be recorded.

Implementations: `PostgresRepository` and `InMemoryRepository`. Both MUST pass the same repository test suite.
`PostgresRepository` raises `UnknownTenantError` (a `StoreError`) for a context whose tenant does not exist. `InMemoryRepository` does not check that the tenant exists.
`PostgresRepository` uses the pg8000 driver through SQLAlchemy; a plain `postgresql://` URL selects it.

`TenantContext` is defined in `tenancy.md`.

Added in 1.6.0 (additive, migration 0007):
```python
class TenantRepository(Protocol):
    governance_profiles: GovernanceProfileRepo; promotion_paths: PromotionPathRepo; change_requests: ChangeRequestRepo
    review_tasks: ReviewTaskRepo; freezes: FreezeRepo; integrations: IntegrationRepo; packages: PackageRepo
    evidence: EvidenceRepo; drift_findings: DriftFindingRepo   # in addition to the 1.3.0 attributes
class GovernanceProfileRepo(Protocol):    # environment_id None is the tenant default
    def set(self, environment_id: str | None, **fields) -> GovernanceProfileRecord | None: ...   # upsert
    def get(self, environment_id: str | None) -> GovernanceProfileRecord | None: ...
    def list(self) -> list[GovernanceProfileRecord]: ...
class PromotionPathRepo(Protocol):
    def set(self, project_id: str, ordered_environment_ids: list[str]) -> PromotionPathRecord | None: ...
    def get(self, project_id: str) -> PromotionPathRecord | None: ...
class ChangeRequestRepo(Protocol):
    def create(self, environment_id, plan_run_id, blueprint_version, details, kind=ChangeRequestKind.standard, ticket_ref=None) -> ChangeRequestRecord | None: ...
    def get(self, change_request_id: str) -> ChangeRequestRecord | None: ...
    def list(self, environment_id: str | None = None, plan_run_id: str | None = None) -> list[ChangeRequestRecord]: ...
    def update(self, change_request_id: str, **changes) -> ChangeRequestRecord | None: ...   # ticket_ref, apply_run_id
    def accept_break_glass(self, change_request_id: str, reason: str) -> tuple[ChangeRequestRecord, ReviewTask] | None: ...
    def close(self, change_request_id, state: ChangeRequestState, evidence_ref, evidence_checksum) -> ChangeRequestRecord | None: ...
class ReviewTaskRepo(Protocol):
    def create(self, change_request_id: str, assignee: str | None = None) -> ReviewTask | None: ...
    def get(self, task_id: str) -> ReviewTask | None: ...
    def list(self, change_request_id: str | None = None) -> list[ReviewTask]: ...
    def set_state(self, task_id: str, state: Literal["open", "done", "overdue"]) -> ReviewTask | None: ...
    def set_ticket_ref(self, task_id: str, ticket_ref: str) -> ReviewTask | None: ...   # break-glass ticket recorded after the change
class FreezeRepo(Protocol):
    def create(self, environment_ids: list[str], start: datetime, end: datetime, reason: str) -> FreezeRecord | None: ...
    def list(self) -> list[FreezeRecord]: ...
class IntegrationRepo(Protocol):
    def put(self, kind: str, config: dict, secret_ref: SecretRef) -> IntegrationRecord: ...   # upsert by kind
    def get(self, kind: str) -> IntegrationRecord | None: ...
    def list(self) -> list[IntegrationRecord]: ...
class PackageRepo(Protocol):
    def create(self, change_request_id: str, content: dict, checksum: str, expected_version: int | None = None) -> ImplementationPackageRecord | None: ...  # ConflictError when expected_version is not the next version
    def get(self, package_id: str) -> ImplementationPackageRecord | None: ...
    def latest(self, change_request_id: str) -> ImplementationPackageRecord | None: ...
    def list(self, change_request_id: str) -> list[ImplementationPackageRecord]: ...
    def set_ticket_ref(self, package_id: str, ticket_ref: str) -> ImplementationPackageRecord | None: ...
class EvidenceRepo(Protocol):
    def create(self, change_request_id: str, content: dict, checksum: str) -> EvidenceBundleRecord | None: ...
    def get_for(self, change_request_id: str) -> EvidenceBundleRecord | None: ...
class DriftFindingRepo(Protocol):
    def create(self, environment_id: str, summary: dict, run_id: str | None = None, incident_id: str | None = None) -> DriftFindingRecord | None: ...
    def list(self, environment_id: str | None = None) -> list[DriftFindingRecord]: ...
```
Migration 0007 adds `governance_profiles`, `promotion_paths`, `change_requests`, `review_tasks`, `freezes`, `integrations`, `implementation_packages`, `evidence_bundles` and `drift_findings`, each with `tenant_id NOT NULL`, an index on it and forced RLS. `dpe_app` gets no DELETE grant. `freezes`, `evidence_bundles` and `drift_findings` are insert-only; the other tables allow SELECT, INSERT and UPDATE. Unique keys: `(tenant_id, project_id)` on promotion paths, `(tenant_id, kind)` on integrations, `(change_request_id, version)` on packages, `(change_request_id)` on evidence bundles, `(tenant_id, environment_id)` on profiles plus a partial unique index on `(tenant_id) WHERE environment_id IS NULL` for the tenant default.
Rules: a missing or other-tenant id (including a plan run, environment, project or change request named in a create) returns `None`, never raises. Each mutation appends one audit event (`change_request.created|updated|closed`, `break_glass`, `review_task.created|state_changed`, `governance_profile.set`, `promotion_path.set`, `freeze.created`, `integration.put`, `package.created|ticket_set`, `evidence.created`, `drift_finding.created`). `accept_break_glass` sets `kind=break_glass`, `reason` and `break_glass_approved_by` (the context user), creates the review task and appends `break_glass` in one transaction; a blank reason raises `ValueError`. `close` accepts only `applied`, `failed` or `cancelled` (`ValueError` otherwise). A change request in one of those states is immutable: update, close and accept_break_glass raise `ImmutableRecordError`, and a database trigger rejects the UPDATE for every role. A second evidence bundle for a change request raises `ConflictError`. `integrations.put` raises `StoreError` for a `SecretRef` whose scope is not the tenant. `governance_profiles.set` raises `ValueError` for unknown fields or invalid values.
Added in 1.7.0 (additive, migration 0008):
```python
class TenantRepository(Protocol):
    triage: TriageRepo; access_notices: AccessNoticeRepo; webhook_throttle: WebhookThrottleRepo   # plus the 1.6.0 attributes
class IncidentRepo(Protocol):
    def get_by_source_ref(self, source_ref: str) -> Incident | None: ...
    def create_or_get(self, severity, title, resource_id=None, source_ref=None, environment_id=None) -> tuple[Incident, bool]: ...   # (incident, created)
class RemediationRepo(Protocol):
    def claim_selected(self, remediation_id: str) -> Remediation | None: ...       # atomic proposed -> selected, None when not proposed
    def finalize_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None: ...
    def release_claim(self, remediation_id: str) -> Remediation | None: ...        # selected without a run -> proposed
class AccessGrantRepo(Protocol):
    def request_revoke(self, grant_id: str) -> AccessGrantRecord | None: ...       # sets revoke_requested_at, idempotent
class TriageRepo(Protocol):
    def reserve(self, incident_id: str) -> tuple[TriageEntry, bool] | None: ...    # (entry, reserved_now); None for an unknown incident
    def complete(self, incident_id, cause_kinds, summary, actions, pending_decisions) -> TriageEntry | None: ...
    def release(self, incident_id: str) -> bool: ...                               # drops a reserved entry only
    def get(self, incident_id: str) -> TriageEntry | None: ...
    def list(self) -> list[TriageEntry]: ...
class AccessNoticeRepo(Protocol):
    def create(self, user_id: str, request_id: str, kind: str, message: str = "") -> AccessNotice | None: ...
    def list_for_user(self, user_id: str, unread_only: bool = False) -> list[AccessNotice]: ...
    def mark_read(self, notice_id: str) -> AccessNotice | None: ...
class WebhookThrottleRepo(Protocol):
    def hit(self, registration_id: str, window_start: datetime) -> int | None: ...  # atomic increment, returns the new count
    def prune(self, before: datetime) -> int: ...
```
Migration 0008 adds `triage_records` (unique `(tenant_id, incident_id)`, state `reserved|done`), `access_notices`, `webhook_audit_throttle` (unique `(tenant_id, registration_id, window_start)`), the nullable column `access_grants.revoke_requested_at` and the partial unique index `incidents (tenant_id, source_ref) WHERE source_ref IS NOT NULL`. Each new table has `tenant_id NOT NULL`, an index on it and forced RLS. `dpe_app` gets SELECT, INSERT and UPDATE on all three, plus DELETE on `triage_records` (release a reservation) and `webhook_audit_throttle` (prune). The migration fails on a database that already holds two incidents of one tenant with the same `source_ref`; resolve them first.
Rules: `create_or_get` returns the existing incident with `created=False` when the tenant already has that `source_ref`, and appends `incident.opened` only when it creates. The unique index decides races on PostgreSQL. `claim_selected` returns `None` for a missing, other-tenant or non-`proposed` remediation and appends `remediation.claimed`. `finalize_selected` (audit `remediation.selected`) needs a claimed remediation without a run and raises `InvalidTransitionError` otherwise; `release_claim` (audit `remediation.claim_released`) needs the same state. `mark_selected` is unchanged. `request_revoke` appends `access_grant.revoke_requested` once, returns the grant unchanged when already requested, and raises `InvalidTransitionError` for an `expired` or `revoked` grant; `set_state` also accepts the field `revoke_requested_at`. `triage`, `webhook_throttle` append no audit event and do not check suspension, because they are system bookkeeping (the throttle exists to bound audit writes). `access_notices` writes append no audit event and follow the suspension rule. A missing or other-tenant incident, request, registration or notice returns `None`.
Added in 1.9.0 (additive, migration 0009): authentication realms. Protocols in `protocol_ext.py`.
```python
class TenantRepository(Protocol):
    realms: RealmRepo; role_mappings: RoleMappingRepo; local_users: LocalUserRepo; auth_sessions: SessionRepo
class PlatformRepository(Protocol):
    realms: PlatformRealmRepo; signing_keys: SigningKeyRepo
class RealmRepo(Protocol):
    def create(self, type, name, config=None, enabled=True, order=None) -> AuthRealm: ...   # type native|oidc|jwt
    def get(self, realm_id) -> AuthRealm | None: ...
    def list(self) -> list[AuthRealm]: ...                      # by (order, created_at, id)
    def update(self, realm_id, **fields) -> AuthRealm | None: ...   # name, enabled, config, order
    def delete(self, realm_id) -> bool: ...
    def reorder(self, ids: list[str]) -> bool: ...              # False and no change when any id is not the tenant's
class RoleMappingRepo(Protocol):   # create(name, roles, rules, enabled=True), get, list, update(**fields), delete
class LocalUserRepo(Protocol):     # create, get, get_by_username, list, update_password, record_failure, record_success, lock, clear_lock (FEAT-002), set_mfa, set_status, consume_recovery_code (1.10.0)
class SessionRepo(Protocol):
    def create_family(self, user_id, realm_id, token_hash, expires_at) -> AuthSession: ...
    def get(self, family_id) -> AuthSession | None: ...                    # the family id is the session id (FEAT-002)
    def get_by_hash(self, token_hash) -> AuthSession | None: ...            # current hash only
    def rotate(self, presented_hash, new_hash) -> tuple[str, AuthSession | None]: ...   # "ok" | "reuse" | "unknown"
    def revoke_family(self, family_id, reason="logout") -> bool: ...
    def revoke_user(self, user_id, reason="password_changed") -> int: ...
class PlatformRealmRepo(Protocol):
    def find_by_binding(self, issuer, audience) -> AuthRealm | None: ...    # oidc and jwt realms of any tenant
    def list_for_tenant(self, tenant_id) -> list[AuthRealm]: ...
    def list_platform(self) -> list[AuthRealm]: ...
    def create_platform(self, type, name, config=None, enabled=True, order=None) -> AuthRealm: ...
class SigningKeyRepo(Protocol):    # create(kid, secret_ref, not_before, retire_after=None), get_by_kid, list, set_status(kid, status, retire_after=None)
```
Migration 0009 adds `auth_realms` (`tenant_id` NULL for a platform realm), `role_mappings`, `local_users`, `auth_sessions` and `auth_signing_keys` (platform only, no `tenant_id`). Tables with `tenant_id` have an index, forced RLS and `tenant_isolation`. `dpe_app` has SELECT, INSERT, UPDATE, DELETE on `auth_realms` and `role_mappings`, and SELECT, INSERT, UPDATE on `local_users` and `auth_sessions`. `dpe_platform` has the `platform_access` policy on `auth_realms` and `auth_signing_keys`. Unique: realm name per tenant and per platform (case-insensitive), `(lower(config->>'issuer'), config->>'audience')` across all oidc and jwt realms, role mapping name per tenant, username per tenant (case-insensitive), session `family_id`, signing `kid`. The migration copies tenant settings `oidc_issuer`, `oidc_audience`, `idp_groups_claim` and `idp_group_roles` into an `oidc-migrated` realm and `oidc-migrated-<role>` mappings (skipped when the binding is already taken).
Rules: a missing or other-tenant id returns `None` or `False`, `reorder` included. A second oidc or jwt realm with a bound `(issuer, audience)` (issuer compared case-insensitively) raises `ConflictError("realm binding already in use")`, which names no tenant. A duplicate realm, mapping or username raises `ConflictError`. Realm `config` holds `SecretRef` dicts only: a key such as `client_secret` with a non-reference value raises `ValueError`, and a reference whose scope is not the tenant (`platform` for platform realms and signing keys) raises `StoreError`. `roles` must be a non-empty list of viewer, builder, approver or admin (`ValueError`). Audit events: `auth_realm.created|updated|deleted|reordered`, `role_mapping.created|updated|deleted`, `local_user.created|password_changed|login_failed|login_succeeded|locked|mfa_changed|status_changed`, `auth_session.created|revoked|user_revoked|reuse_detected`. Metadata never holds hashes, passwords or recovery codes. `rotate` appends no event on success (routine); on `reuse` it revokes the whole family (`revoked_reason` `reuse`) and appends one. Platform realm and signing key writes append no event (no tenant chain). Writes of a suspended tenant raise `TenantSuspendedError`. The tenant setting `native_login` (`enabled`, `break_glass_only`, `disabled`; default `enabled`) is validated by `validate_native_login` and read by `native_login_mode` in `models_ext.py`.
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
- 1.4.0: add `state_backends` (`StateBackendRepo`) and `run_logs` (`RunLogRepo`) and the `jobs` queue table, which is used only by `dpe_worker` (migration 0005).
- 1.5.0: add `remediations`, `notification_channels`, `dataobs_registrations` (with the platform lookup), `connector_integrations`, `access_requests`, `access_grants`, `platform_resources` and `connector_plugins`; add `IncidentState.cleared` and `Incident.environment_id` (migration 0006).
- 1.6.0: add governance repositories (`governance_profiles`, `promotion_paths`, `change_requests`, `review_tasks`, `freezes`, `integrations`, `packages`, `evidence`, `drift_findings`) and migration 0007.
- 1.6.1: `PackageRepo.create` takes an optional `expected_version` and raises `ConflictError` when the version the store would assign differs (additive).
- 1.6.2: `ReviewTask` gains `ticket_ref` and the state `overdue`; `ReviewTaskRepo.set_ticket_ref` (audit `review_task.ticket_set`). Migration 0007 adds the `review_tasks.ticket_ref` column and widens the state check (the migration is not released yet, so it is edited in place).
- 1.7.0: add `triage`, `access_notices` and `webhook_throttle`; `IncidentRepo.get_by_source_ref` and `create_or_get`; `RemediationRepo.claim_selected`, `finalize_selected` and `release_claim`; `AccessGrantRepo.request_revoke` and `AccessGrantRecord.revoke_requested_at`; migration 0008 (unique `(tenant_id, source_ref)` on incidents).
- 1.7.1: `UserRepo.get_by_subject(idp_subject)` returns the first user with that IdP subject (platform access only, used by `GET /v1/me` to find the memberships of an OIDC caller). No schema change.
- 1.8.0: `StateBackendRepo.replace(environment_id, strategy, config)` changes the one backend of an environment in place (status back to `pending`, `verified_at` cleared, audit `state_backend.replaced`), returns `None` for a missing or other-tenant environment and raises `ConflictError` when there is no backend. No schema change.
- 1.9.0: add authentication realms: `realms`, `role_mappings`, `local_users`, `auth_sessions` on the tenant repository, `realms` and `signing_keys` on the platform repository, and migration 0009.
- 1.10.0 (additive, migration 0010): `LocalUser.password_expires_at`; `LocalUserRepo.create` and `update_password` take an optional `password_expires_at` (stored only with `must_change_password`); `LocalUserRepo.consume_recovery_code(user_id, code_hash) -> bool` removes one recovery hash atomically (row lock in PostgreSQL), so only one concurrent caller gets True. Migration 0010 rewrites `local:<username>` mappings to `realm_id` and `subject` rules and copies remaining legacy tenant OIDC settings into `oidc-migrated` realms.
- 1.11.0 (additive, migration 0012): `TenantRepository.sre` (`SreRepo`): desired state of SLOs, alert rules and anomaly jobs with the Kibana sync result per item (`sync_state` `pending`, `synced` or `sync_failed`, `sync_error` code, `pending_delete`), JSON documents for on-call schedules, runbooks, handover reports and alert groups, standing approvals with `approval_consume` (one conditional UPDATE in PostgreSQL, so concurrent callers cannot spend more than `max_uses`; expiry is checked in the same statement), and the per-tenant Night_Shift shift start and Alert_Zero counters. Tables `sre_configs`, `sre_records`, `standing_approvals`, `sre_state`, each with `tenant_id` and forced row-level security. Writes of configs, schedules, runbooks and approvals raise `TenantSuspendedError` for a suspended tenant; handover reports, alert groups, sync marks, counters and shift start stay writable (system bookkeeping).
