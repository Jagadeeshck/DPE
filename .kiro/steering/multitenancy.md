---
inclusion: always
---

# Multi-tenancy rules

Model: shared control plane, `tenant_id` on every row, enforced in the repository layer and again by PostgreSQL row-level security (`SET LOCAL app.tenant_id`).

## Rules

1. **`tenant_id` on every record.** Every tenant-owned table, document, index entry, job, log line and audit event carries exactly one `tenant_id`.
2. **Tenant comes from the credential only.** Derive `TenantContext(tenant_id, user_id, role, tenant_status)` in the authenticator. Routes get it only through the `tenant_ctx` dependency. Never read the tenant from a body, query string, header or path to decide scope.
2a. **Roles may span Tenants, tokens never do.** A Role's scope is one Tenant, a list or `*`. A token is issued for exactly one Tenant chosen from the user's grants; switching Tenant issues a new token. Tenant admins create Roles for their own Tenant only; multi-tenant Roles are platform-only.
3. **Mismatched tenant id is rejected.** If a request carries a `tenant_id` that differs from the context, return 403.
4. **Cross-tenant access looks like 404.** Reading, updating or deleting another tenant's resource must return the same response as a nonexistent id. Repositories return `None` and routes map it to 404. Never return 403 for "exists but not yours".
5. **Repositories are tenant-bound.** Use `repository.for_tenant(ctx)`. No query without the tenant filter, no `get_by_id` across tenants.
6. **Suspended tenants are read-only.** Reject non-GET requests and new Deployment_Runs with 403.
7. **Audit is append-only** and tenant-filtered on read. Each event: actor, action, resource, tenant, timestamp, hash chained to the previous event of the tenant.
8. **Terminal Deployment_Runs are immutable.**
9. **Workers run with the run's TenantContext.** Working directory `/work/{tenant}/{project}/{environment}/{run}`. State key `tenants/{tenant}/projects/{project}/envs/{environment}`. These keys must be injective per (tenant, project, environment). One job uses one role in one account.
10. **Cloud resources carry tags** `dpe_tenant`, `dpe_project`, `dpe_environment`.
11. **DataObs is tenant-bound.** Index pattern `dataobs-{tenant}-*`, tenant term filter on every query, caller filters only under `must`. No raw Elasticsearch pass-through. The browser never calls DataObs directly.
12. **Quotas and usage are per tenant** and returned only to that tenant.

## Required tests for any tenant-scoped change

- A cross-tenant read, update and delete each return 404.
- A body or path `tenant_id` that differs from the context returns 403.
- A suspended tenant cannot write.
- Run the tenant isolation suite before finishing.
