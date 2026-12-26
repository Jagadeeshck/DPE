---
inclusion: always
---

# Product context

DPE (Data Platforms Engine) is a multi-tenant platform that lets an organization provision, monitor, analyze and fix data platforms in its own cloud accounts. It is one console for build, monitor, analyze and fix. DPE is proprietary software owned by KJC InfoTech Limited.

Full spec: `.kiro/specs/dpe-multitenant-platform/` (requirements.md, design.md, tasks.md). Read the relevant section before changing behavior.

## What DPE does

- Provisions streaming, relational database, search, object storage, compute and observability components in customer clouds. Target order: **AWS** (pilot cloud, validated first), then Azure, GCP, VMware, IBM Cloud, Oracle Cloud Infrastructure, all through the same Provider_Contract. Azure and GCP adapters exist but are preview until validated on real accounts.
- Deploys into Tenant_Accounts in the customer's own organization: an existing account the Tenant supplies, or (release 0.2) a new one created by Account_Vending through plan, approval and apply in the customer's management account. Agents never vend accounts.
- Release 0.2 adds Roles with tenant scope (Elasticsearch-style), an admin console with DPE self-observability, an onboarding wizard, a routable plus isolated (`100.64.0.0/16`) network model, a capability catalog per cloud, telemetry profiles per service, and a marketplace extension point. See Requirements 25 to 30.
- Built-in observability through the Observability_Gateway. **Pilot: Elasticsearch and Kibana 9.6 used directly, bundled (single node, Elastic trial license, pilot only) in all three install modes. Production uses customer-supplied endpoints.** DataObs (multi-tenant, Elasticsearch-native, OpenTelemetry-based) is added later behind the same gateway for data quality, lineage and pipelines. The UI shows observability data inside the DPE console.
- Runs in three install modes: Kubernetes (Helm), a single host (docker-compose), and self-managed VMs without containers (Ansible and systemd).
- Connects tenants to existing External_Platforms (Snowflake first) through governed access requests.
- Governs change: plan, policy check, approval, apply, promotion path, change windows, ServiceNow tickets, evidence bundles, drift detection.

## Current state (what exists today)

| Area | Present | Gap to close |
|---|---|---|
| Deploy engine `src/dpe` | CLI, config, tfvars, runner, secrets, config management | Tenant-aware worker, state backends |
| Control plane `src/dpe_api` | `app.py`, `auth.py`, `store.py` (in-memory), `jobs.py` (in-process), `policy.py`, `audit.py`; 4 roles by token; plan/approve/apply | No tenants, no OIDC, no Workspace/Environment, no persistence, no queue, retry or cancel |
| Agents `src/dpe_agents` | 7 deterministic agents, in-memory audit | No persistence, no LLM abstraction, no incident agents |
| Terraform `terraform/{aws,gcp,azure}` | Flat `main.tf` per cloud, observability files; AWS and GCP most complete | Azure partial (no networking), no module-per-component, no tenant tags, no VMware |
| Observability | OTel collector Ansible role (`ansible/roles/otel`) | Not DataObs, not tenant-aware, not in the UI |
| Frontend `frontend/` | React + Vite wizard (project, cloud, components, requirements, validation, deployment), Vitest | No auth, tenant admin, monitoring, incidents |
| Not yet present | `src/dpe_store`, `src/dpe_worker`, `src/dpe_state`, `src/dpe_providers`, `src/dpe_obs`, `src/dpe_connectors`, `migrations/`, `helm/`, `branding/`, `docs/contracts/` | Created by the spec tasks |

Check the tree before assuming a path exists. The target layout is in `structure.md`.

## Non-negotiable behavior

- Every tenant-owned record belongs to exactly one tenant. See `multitenancy.md`.
- Nothing changes in a cloud account without plan, then approval, then apply. Agents never apply.
- Raw secrets are never stored, logged or returned. See `security-and-secrets.md`.
- DataObs requires Elasticsearch and Kibana 9.6 or later.
