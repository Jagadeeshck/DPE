# ADR 0001: Shared control plane with row-level security

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

DPE serves many organizations. Running one control plane per tenant gives the strongest separation but multiplies
operations work for a small team. Running one shared control plane is cheap to run, but a single missing filter would
leak data across tenants.

## Decision

One shared control plane. Every tenant-owned row carries `tenant_id`. Isolation is enforced twice:

1. In the repository layer. `repository.for_tenant(ctx)` returns a tenant-bound repository, and there is no query
   without the tenant filter.
2. In PostgreSQL. Tenant tables enable and force row-level security with a `tenant_isolation` policy on
   `app.tenant_id`, which the repository sets transaction-locally. The application role `dpe_app` is subject to it.

The tenant comes only from the credential. A foreign resource returns 404, the same as a missing one.

## Consequences

- Cheapest to operate: one database, one API deployment, one job queue.
- A bug in one layer is caught by the other. Both are tested (`tests/tenancy`, run against the in-memory repository and
  PostgreSQL).
- Every new table needs `tenant_id`, a policy and a cross-tenant test. Migrations are forward-only.
- Noisy-neighbour effects are possible. Quotas per tenant bound them.
- Customers that need a physically separate control plane are not served by this model in the pilot.

See [tenancy.md](../tenancy.md) and the [tenancy contract](../../contracts/tenancy.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
