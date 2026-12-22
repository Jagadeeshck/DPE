# State Backend Contract

- **Version:** 1.0.0
- **Producer:** WS3 (`src/dpe_state/`, `src/dpe_worker/`)
- **Consumers:** WS1 (verify routes), WS4, WS5, WS6 (`ProviderAdapter.backend_config`)
- **Requirements:** 8, 17, 16.7

## Interface

```python
class StateBackend(Protocol):
    strategy: str   # "tenant_account" | "tfc_workspace" | "platform_managed"
    def verify(self, account: TenantAccount, resolver: SecretResolver) -> BackendCheck: ...  # access, lock, encryption
    def init_config(self, ctx: RenderContext) -> dict: ...   # backend block or workspace reference
    def acquire_lock(self, ctx: RenderContext) -> LockHandle: ...
```

Strategies:

| Strategy | Use |
|---|---|
| `tenant_account` (default) | State and lock in the tenant's account (S3 plus DynamoDB or S3 lockfile, GCS, Azure Blob). Worker assumes a tenant-provided role. |
| `tfc_workspace` | Tenant's own HCP Terraform or Terraform Enterprise workspace, run through its API. |
| `platform_managed` | DPE-held state, encrypted per tenant. Local development and proof of concept only. |

Related job queue interfaces (`JobQueue`, `JobRunner`) are in `src/dpe_worker/` and follow the design document. Their signatures are part of this contract:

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

## Invariants

1. State key is `tenants/{tenant}/projects/{project}/envs/{environment}` within the environment's backend. It is injective per triple and no key is a prefix of another.
2. Before any run the worker checks: the run's account equals the account bound to the environment, the backend status is `active`, and the lock can be acquired. Any failure ends the run before Terraform changes anything, with `state_backend_unavailable` or `account_mismatch`.
3. A job assumes one role in one account. It never receives credentials for a second account.
4. `state_backends.config` holds no secrets (bucket, table, workspace id only).
5. `platform_managed` is refused outside development mode.
6. `verify` checks access, lock and encryption and reports each separately. A backend is `active` only after `verify` passes.
7. Configuration is OpenTofu compatible.
8. A job runs with an empty environment plus the resolved credentials of its tenant connection. Logs are redacted before write.
9. Claiming uses `SELECT ... FOR UPDATE SKIP LOCKED`. A job is held by at most one worker.
10. Retryable errors (network, throttling, lock contention) retry with exponential backoff up to `max_attempts`. Validation and policy errors never retry.
11. A stale heartbeat marks the job `interrupted`: plan jobs are requeued, apply jobs go to `needs_review` and are never blindly re-applied.
12. Drift jobs run `plan -refresh-only` and never apply.

## Change rules

See `README.md` common rules. Additionally:

- A new strategy is minor.
- Changing the state key format, lock behavior or the pre-run checks is major and needs a state migration plan.
- Adapters must not read backend settings from anywhere except `backend_config`.

## Change log

- 1.0.0: initial version.
