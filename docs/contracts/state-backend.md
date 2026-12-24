# State Backend Contract

- **Version:** 1.5.0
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

### Additive in 1.3.0
```python
class CredentialIssuer(Protocol):
    def issue(self, tenant_repo, account, resolver, ctx, run_id: str | None = None) -> JobCredentials: ...

class IdentityVerifier(Protocol):   # preflight account identity check
    def caller_account(self, provider_id: str, env: Mapping[str, str]) -> str: ...
```
Preflight fails with `account_mismatch` when the credential account differs from `TenantAccount.external_id`. `AwsAssumeRoleCredentialIssuer` is selected by connection `auth_mode` (`aws_assume_role`, default `json_env`). `AwsStorageClient` probes with its own item and only reads the Terraform lock item. `VerificationTasks` in the worker verifies pending connections, accounts and state backends. `python -m dpe_worker` reads its settings from the environment.
### Additive in 1.1.0
```python
class JobQueue(Protocol):   # the five methods above plus
    def enqueue(self, run_id: str, ctx: TenantContext, *, account_id: str | None = None,
                max_attempts: int | None = None) -> Job: ...   # now returns the Job
    def get(self, job_id: str, tenant_id: str | None = None) -> Job | None: ...
    def get_for_run(self, tenant_id: str, run_id: str) -> Job | None: ...
    def requeue(self, job_id: str, delay_seconds: float, error: str | None = None) -> None: ...
    def recover_stale(self, stale_before: datetime, worker_id: str | None = None) -> list[Job]: ...
    def resolve_interrupted(self, job_id: str, status: JobStatus) -> None: ...   # queued | needs_review
```
- `enqueue` snapshots the run's action and account (`account_id` defaults to the environment's bound account). A run of another tenant, or a missing run, raises `JobNotFoundError`. A suspended tenant raises `TenantSuspendedError`. A run with an active job raises `ConflictError`.
- `get(job_id, tenant_id)`, `get_for_run` and `request_cancel(job_id, tenant_id)` return `None` for another tenant's job, exactly like a missing one. `cancel_run(queue, repository, ctx, run_id)` is the tenant-bound entry point for the control plane.
- `heartbeat` returns `False` unless the job is `running`. `recover_stale` interrupts running jobs with a stale heartbeat, or held by `worker_id` (restart), and returns every interrupted job.
- `BackendCheck(access, lock, encryption)` is the return type of `verify` (`passed` is true only when all three pass). `release_lock(handle)` is provided by every backend. `bootstrap_reference(provider)` names the Terraform module that creates the state bucket (and lock table) for a provider.
- `ModePolicy` allows `platform_managed` only in development mode or for a proof-of-concept tenant. A tenant is a proof-of-concept tenant when `Tenant.settings["poc"]` is exactly `true`.

## Invariants

1. State key is `tenants/{tenant}/projects/{project}/envs/{environment}` within the environment's backend. It is injective per triple and no key is a prefix of another. Tenant, project, environment and run ids are canonical lowercase UUIDs (a fixed id length is what makes the key prefix-free); other ids raise `InvalidIdentifierError`.
2. Before any run the worker checks: the run's account equals the account bound to the environment, the backend status is `active`, and the lock can be acquired. Any failure ends the run before Terraform changes anything, with `state_backend_unavailable`, `account_mismatch` or `secret_unavailable`. The run's account is the job's `account_id`, snapshotted at enqueue and compared with the environment's current account. Retryable: backend unreachable or lock held. Not retryable: missing, inactive or foreign backend, strategy not allowed in this mode, account mismatch (including credentials for another account), unresolvable credentials. The run ends `failed` with the code in `run.error`.
3. A job assumes one role in one account. It never receives credentials for a second account.
4. `state_backends.config` holds no secrets (bucket, table, workspace id only).
5. `platform_managed` is refused outside development mode.
6. `verify` checks access, lock and encryption and reports each separately. A backend is `active` only after `verify` passes.
7. Configuration is OpenTofu compatible.
8. A job runs with an empty environment plus the resolved credentials of its tenant connection. Logs are redacted before write. The child process environment is exactly `TF_IN_AUTOMATION`, `TF_INPUT` and the job credentials; the child runs in its own session and is stopped with SIGTERM, then SIGKILL after a grace period.
9. Claiming uses `SELECT ... FOR UPDATE SKIP LOCKED`. A job is held by at most one worker.
10. Retryable errors (network, throttling, lock contention) retry with exponential backoff up to `max_attempts`, which is the retry limit N: a job that fails with a retryable error every time runs N + 1 times. A retry requeues the job only and the run stays `running`. Validation and policy errors never retry. Plan and drift (refresh-only) jobs retry on any retryable error. Apply and destroy jobs retry only when the failure happened before Terraform could change anything: pre-run check failures (held lock, unreachable backend, credentials) and a failed `terraform init`. A retryable error after `terraform apply` or `destroy` has started ends the job and the run in `needs_review` and is never retried.
11. A stale heartbeat marks the job `interrupted`: plan jobs are requeued, apply jobs go to `needs_review` and are never blindly re-applied.
12. Drift jobs run `plan -refresh-only` and never apply.

## Change rules

See `README.md` common rules. Additionally:

- A new strategy is minor.
- Changing the state key format, lock behavior or the pre-run checks is major and needs a state migration plan.
- Adapters must not read backend settings from anywhere except `backend_config`.

## Change log

- 1.0.0: initial version.
- 1.1.0: additive. Extra `JobQueue` methods and `enqueue(..., account_id, max_attempts)`; `max_attempts` means retries; pre-run failure codes with retry classes (adds `secret_unavailable`); UUID requirement for key derivation; proof-of-concept tenant definition; `BackendCheck`, `release_lock` and bootstrap references.
- 1.2.0: additive clarification of invariant 10. Apply and destroy jobs retry only before Terraform could change anything (pre-run checks, `terraform init`). A retryable error after apply or destroy started sends the job and run to `needs_review`. `JobResult.change_started` carries the phase. The runner resolves `terraform_bin` to an absolute path.
- 1.3.0: additive. CredentialIssuer.issue takes run_id; IdentityVerifier and the preflight account identity check (account_mismatch when the credential account differs from TenantAccount.external_id); AwsAssumeRoleCredentialIssuer and connection auth_mode; AwsStorageClient lock semantics (probe item, Terraform lock item only read); worker VerificationTasks verifies pending connections, accounts and state backends; python -m dpe_worker settings.
- 1.4.0: additive. Secret names for `aws-secretsmanager` live under `dpe/tenants/<tenant_id>/`; the resolver and the backend refuse other names. `AwsSecretsManagerBackend.fetch_for_tenant` reads through the secrets-reader role with the session tag `dpe_tenant` (`DPE_AWS_SECRETS_READER_ROLE_ARN`). The role ARN account is checked against `TenantAccount.external_id` before any AssumeRole, in the probe (`AwsAdapter.check_connection`) and in the run path (`AwsAssumeRoleCredentialIssuer`), through one function (`dpe_providers.aws.role_arn.role_in_account`). No schema or migration change.
- 1.5.0: additive. Replacing a backend: `POST /v1/environments/{id}/state-backend/replace` (admin only, audited as `state_backend.replaced`) changes the strategy and config of the environment's one backend in place. It is refused with `runs_in_progress` while a run of the environment is queued or running, the record returns to `pending` and `verified_at` is cleared, so invariants 2 and 6 apply again until `verify` passes. Terraform state is not moved. `StateBackendRepo.replace`. `CredentialIssuer.issue` takes an optional `verification_id`; a verification without a run uses the session name `dpe-verify-<tenant12>-<verification_id12>` (the id of the verified record). The worker reconciles governed applies (`GovernanceService.finalize_quietly` after a terminal apply or destroy run, `reconcile` on the scheduled tick). `DPE_DEV_MODE` is parsed by `dpe.secrets.parse_dev_mode` in the API and the worker; unknown values mean false. No schema or migration change.
