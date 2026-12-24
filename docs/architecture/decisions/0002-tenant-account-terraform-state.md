# ADR 0002: Terraform state in the tenant account, behind a pluggable backend

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

Terraform state can hold secrets. DPE deploys into accounts that customers own. Putting every tenant's state in one
shared backend would let one credential set reach all tenants' state, and HashiCorp advises against CLI workspaces for
strong isolation. Customers also want state under their own encryption keys and in their own region.

## Decision

A `StateBackend` interface with three strategies, and `tenant_account` as the default:

| Strategy | Use |
|---|---|
| `tenant_account` | State and lock live in the tenant's own account (S3 and DynamoDB on AWS). The worker assumes a tenant-provided role. One state key per environment: `tenants/{tenant}/projects/{project}/envs/{environment}` |
| `tfc_workspace` | The tenant's existing HCP Terraform or Terraform Enterprise workspace |
| `platform_managed` | State held by DPE. Development mode and PoC tenants only |

DPE ships a bootstrap module (`terraform/aws/modules/state_bootstrap`) that the tenant runs once. Plan, apply and destroy
are refused until the backend is `active`, and a run whose credential account differs from the registered account
ends before Terraform changes anything.

## Consequences

- Strongest isolation. DPE holds no state in the default mode.
- The tenant must run a bootstrap before the first plan.
- On `poc` only the AWS `tenant_account` strategy can run. The other two strategy classes exist but the worker wires no
  client for them ([known differences](../known-differences-from-spec.md)).
- The configuration stays OpenTofu-compatible.

See [deployment.md](../deployment.md#state-backends) and the [state backend contract](../../contracts/state-backend.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
