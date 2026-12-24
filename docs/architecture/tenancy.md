# Tenancy

DPE runs one shared control plane for all tenants. A tenant is the customer organization. Isolation rests on two
layers that enforce the same rule: the repository layer and PostgreSQL row-level security. The normative text is
[docs/contracts/tenancy.md](../contracts/tenancy.md) (version 1.5.0). The reasoning is in
[ADR 0001](decisions/0001-shared-control-plane-with-rls.md).

## Tenant model

```mermaid
flowchart TD
    T["Tenant<br/>status: active or suspended"] --> W[Workspace]
    W --> P[Project]
    P --> E["Environment<br/>bound to one Tenant_Account"]
    T --> C["Cloud connection<br/>SecretRef plus non-secret metadata"]
    C --> A[Tenant account]
    A --> E
    E --> SB[State backend]
    E --> GP[Governance profile]
    P --> B["Blueprint<br/>immutable versions"]
    B --> R["Deployment run<br/>plan, apply, destroy"]
    T --> U["Users and realms"]
```

- Every tenant-owned record carries exactly one `tenant_id`: rows, jobs, log lines, audit events and index entries.
- Each Environment binds to one customer-supplied account. DPE never creates cloud accounts.
- When no tenant is configured, the platform runs with one default tenant (`dpe.tenancy.DEFAULT_TENANT_ID`).
- Quotas and usage are per tenant and returned only to that tenant (`PUT /v1/quotas`, `GET /v1/usage`).

## The tenant comes from the credential only

1. The API turns the `Authorization` header into a `TenantContext(tenant_id, user_id, role, tenant_status)` in the
   authenticator. Routes receive it only through the `tenant_ctx` dependency.
2. For a bearer token, the tenant is the one bound to the token's (issuer, audience) pair in a realm record. That pair
   is unique across the `oidc` and `jwt` realms of all tenants. Creating a realm whose pair is already bound returns a
   generic 409 that does not name the other tenant.
3. A request that carries a `tenant_id` (body, path or query) that differs from the context returns 403. Scope is
   never decided from it.
4. A missing, malformed, expired or unknown credential returns 401 with no detail about which check failed.
5. Tokens of the platform realm chain are never accepted by `tenant_ctx`, and tenant tokens are never accepted on
   platform routes.
6. `GET /v1/me` lists the memberships of the signed-in user. Switching tenant means signing in again at that tenant's
   issuer. No route accepts a tenant id to choose scope.

## Row-level security

- Repositories are bound to a tenant with `repository.for_tenant(ctx)`. There is no query without the tenant filter and
  no `get_by_id` across tenants.
- `PostgresRepository` opens each tenant transaction with `set_config('app.tenant_id', <tenant>, true)`, the
  transaction-local form of `SET LOCAL`. Tenant tables enable and force row-level security and carry a
  `tenant_isolation` policy that compares `tenant_id` to `current_setting('app.tenant_id', true)`. The application
  connects as the role `dpe_app`, which is subject to the policy.
- Tables with a `tenant_id` include `memberships`, `workspaces`, `projects`, `connections`, `accounts`,
  `environments`, `blueprints`, `deployment_runs`, `approvals`, `incidents`, `usage_records`, `quotas` and
  `audit_events`. The `tenants` table is also under forced row-level security: `dpe_app` sees only its own row. The
  `users` table is platform-level, and platform administration uses a separate database role (`dpe_platform`).
  Authentication adds `auth_realms` (`tenant_id` is NULL for a platform realm), `role_mappings`,
  `local_users` and `auth_sessions`. The full schema is in `migrations/versions/0001` to `0010`.
- `audit_events` rejects UPDATE, DELETE and TRUNCATE with triggers for every role.
- Both layers are tested: the isolation suite runs against `InMemoryRepository` and against PostgreSQL
  (`make test-pg`).

## Derived keys

Derived keys are injective per tenant, project and environment: no key for one triple is a prefix of the key of another.

| Key | Format |
|---|---|
| Working directory | `/work/{tenant}/{project}/{environment}/{run}` |
| Terraform state key | `tenants/{tenant}/projects/{project}/envs/{environment}` |
| Elasticsearch indices | `dataobs-{tenant}-*` (for one kind: `dataobs-{tenant}-{kind}-*`) |
| Kibana space | `dpe-{tenant}` |
| Cloud resource tags | `dpe_tenant`, `dpe_project`, `dpe_environment` |
| Telemetry attributes | `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component` |
| Cloud secret names | under `dpe/tenants/<tenant_id>/` (AWS Secrets Manager and `platform-file`) |

## Index patterns and Kibana spaces

`python -m dpe_obs.setup_cli --tenant-id <id>` prepares one tenant on the Elasticsearch backend: index templates and
data streams, the tenant's Kibana space, roles with a tenant document filter, and a role mapping. Every query built by
`dpe_obs.query` addresses only the tenant's index pattern, always includes a tenant term filter, and puts caller
filters under `must`. The browser never calls Elasticsearch or Kibana query APIs. Index names reach the gateway only
through a safe-id check on the tenant id.

## The 404 rule

Reading, updating or deleting another tenant's resource returns the same response as a nonexistent id: HTTP 404 with
the body `{"code": "not_found", "message": "Resource not found"}`. Repositories return `None` for a foreign id and the
route maps it to 404. A route never returns 403 for "exists but not yours". The same rule applies to platform
operators: the default tenant's admin routes treat operator accounts as nonexistent.

## Suspended tenants

`POST /v1/tenants/{id}/suspend` makes a tenant read-only. For a suspended tenant:

- every non-GET request returns 403 `tenant_suspended` (the guard allows `GET`, `HEAD` and `OPTIONS`);
- new deployment runs are refused;
- the repository also raises `TenantSuspendedError` on writes, which the API maps to the same 403;
- the scheduled worker still removes expired, unreviewed or revoke-requested access grants and records one audit event
  each, and runs governance bookkeeping for work that started before the suspension.

## Required tests for tenant-scoped changes

A cross-tenant read, update and delete each return 404. A body or path `tenant_id` that differs from the context
returns 403. A suspended tenant cannot write. Run the tenant isolation suite (`tests/tenancy`) before finishing.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
