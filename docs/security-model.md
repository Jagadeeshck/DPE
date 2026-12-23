# DPE security model

This describes how DPE v0.1.0-pilot protects tenants, secrets and cloud accounts. The contracts in `docs/contracts/`
are the normative source. Report vulnerabilities as described in `SECURITY.md`.

## Tenancy

- One shared control plane. Every tenant-owned record, job, log line and audit event carries exactly one `tenant_id`.
- The tenant comes from the verified credential only. The authenticator builds a `TenantContext(tenant_id, user_id,
  role, tenant_status)`, and routes get it through one dependency. A tenant in a body, query string, header or path never
  decides scope.
- A request that names a different `tenant_id` than the credential returns 403.
- Another tenant's resource looks like a missing one: reads, updates and deletes return 404, never 403.
- Repositories are bound to a tenant (`repository.for_tenant(ctx)`). PostgreSQL row-level security enforces the same
  rule again, using `SET LOCAL app.tenant_id`.
- A suspended tenant is read-only. Non-GET requests and new deployment runs return 403.
- Quotas and usage are per tenant and returned only to that tenant.
- Roles: viewer, builder, approver, admin. Permissions are checked per route.
- Authentication: OIDC access tokens (audience equals the tenant's `oidc_audience`; ID tokens are rejected) and hashed
  static API tokens. Unauthenticated access exists only in the explicit local development setting.

## Secrets

- DPE stores and passes references only (`SecretRef`: backend, name, tenant scope). Raw values are never stored,
  logged, returned, audited or placed in an agent input or output.
- A cloud connection holds a reference plus non-secret metadata. Input that names a secret in metadata is refused with
  `PLAINTEXT_SECRET`.
- A reference is resolved only inside the job that needs it, with that job's tenant context. The resolver refuses a
  reference whose scope is a different tenant. `value_from_env` references work only in local development mode.
- `SecretValue` does not print its value in `repr` or `str`. A redactor runs over logs, outputs and error messages, and
  sensitive Terraform outputs are redacted in API responses.
- Error messages for an unresolved reference name the reference, never a value.
- Gitleaks runs in pre-commit and CI. Use `.env.example` and `config/config.example.yaml` for placeholders.
- Pilot limit: the worker reads short-lived cloud credentials from a secret holding environment variables. See
  [release notes](release/0.1.0-pilot.md).

## Plan, approve, apply

1. `plan` creates a run and queues it for a worker. Nothing changes in the account.
2. Policies run on the Blueprint and plan. A blocking failure prevents approval and returns the rule id and a
   remediation message.
3. An approver or admin approves. With separation of duties on, the requester cannot approve. Production needs at least
   one approval. Governance can require N distinct approvers, an open change window, no freeze and a valid ticket.
4. `apply` is accepted only when an approved approval of type `apply` references that plan run and the Blueprint version
   equals the planned version. All of this lives in one function, `can_apply`.
5. `destroy` needs its own approval of type `destroy`.
6. Terminal runs are immutable.

Nothing changes in a cloud account without plan, then approval, then apply.

## Agents never apply

Agent tool permissions are read, generate and validate. Agents cannot approve, apply or destroy. Night_Shift runbooks
run through the normal worker path under an unexpired Standing_Approval, never through an agent. Drift detection reads
only and never applies. Agent calls are recorded in the audit trail with actor type `agent`.

## Audit chain

- Every mutation appends one audit event in the same transaction: actor, action, resource, tenant and timestamp.
- Events of a tenant form a hash chain: each event's hash covers the previous event's hash and the event content.
  The first event links to a fixed genesis value.
- Audit is append and read only. There is no update or delete in the repository, and PostgreSQL triggers reject UPDATE, DELETE and TRUNCATE for every role.
- Reads are filtered by tenant. A broken link is detectable (see "Verify the audit chain" in
  [operations/runbooks.md](operations/runbooks.md)).
- Metadata never contains a secret value, a `SecretRef`, a comment body or statement text.

## Network defaults

- Cloud components are private by default: no public subnets, no internet gateway in the example network, storage with
  all public access blocked, databases not publicly accessible, encryption at rest on.
- A public flag per component must be set deliberately, and policies evaluate it before approval.
- Every cloud resource carries `dpe_tenant`, `dpe_project` and `dpe_environment` tags, checked in CI.
- Terraform state and its lock live in the tenant's account (`tenant_account` strategy). Keys follow
  `tenants/{tenant}/projects/{project}/envs/{environment}`, which is injective per triple.
- Workers run each job with the run's tenant context in `/work/{tenant}/{project}/{environment}/{run}`. One job uses
  one role in one account, and a run whose account differs from the one bound to the environment ends before
  Terraform changes anything.
- Webhooks verify an HMAC signature using a per-tenant secret reference. A bad signature returns 401 and writes a
  security audit event.
- Observability is tenant-bound: index pattern per tenant, a tenant term filter on every query, no raw Elasticsearch
  pass-through, and the browser never calls the observability backend's query API directly.
- Put TLS in front of the console and API. Do not expose the PostgreSQL port.

## Out of scope for the pilot

Penetration testing results, SOC reports, and cloud-side controls you own (account guardrails, SCPs, CloudTrail).
Enable CloudTrail in the sandbox account so you have an independent record of what the role did.
