# DPE product overview
DPE (Data Platforms Engine) is a multi-tenant platform for provisioning, monitoring, analyzing and fixing data
platforms in your own cloud accounts. It is proprietary software of KJC InfoTech Limited. This page describes release
v0.1.0-pilot (`VERSION` `0.1.0-alpha.1`).

## Who it is for
- **Platform and data engineering teams** who build streaming, database, search, storage and compute stacks and want one
  governed path from request to running infrastructure.
- **Approvers and change managers** who need plan, policy results, cost and evidence before anything changes.
- **Tenant administrators** who connect cloud accounts, identity providers and policies for their organization.
- **Operators and viewers** who watch health and incidents inside one console.

## Build, monitor, analyze, fix
| Step | What you do | Where |
|---|---|---|
| Build | Describe a platform as a Blueprint (components, constraints) in the wizard. DPE validates it, runs policy checks and produces a Terraform plan. Nothing changes in your account until a plan is approved and then applied | Build, Approvals |
| Monitor | See resource health, metrics, logs and streams from Elasticsearch and Kibana 9.6, scoped to your tenant, inside the console | Monitor |
| Analyze | Incidents arrive through a signed webhook or from Kibana alerts. The incident agents read evidence through the gateway and propose causes | Incidents |
| Fix | A remediation is proposed as a normal Blueprint change. You select it, it becomes a new Blueprint version and a plan, and it goes through policy, approval and apply like any other change | Incidents, Approvals |

DPE never creates cloud accounts. You supply the account and a role DPE can assume. Agents read, generate and validate.
They never apply or destroy. Every apply needs an approved plan.

## Install modes
- Kubernetes with the Helm chart: [../install/kubernetes.md](../install/kubernetes.md)
- A single host with docker-compose: [../install/compose.md](../install/compose.md)
- Self-managed VMs without containers (Ansible and systemd) on Ubuntu 24.04 and RHEL 9 with Python 3.11 or later:
  [../install/vm.md](../install/vm.md)

Observability uses Elasticsearch and Kibana 9.6 or later. For the pilot DPE can bundle a single-node cluster with an
Elastic trial license in all three install modes. Production uses your own endpoints. DataObs (data quality, lineage,
pipelines) is added later behind the same gateway.

## Sign-in and roles
Each tenant has an ordered chain of authentication realms: native local accounts (argon2id passwords, TOTP optional,
required for the roles a tenant lists), your OIDC provider, JWT for service accounts, and API tokens. Role-mapping rules turn identity facts into one
of four roles: viewer, builder, approver, admin. See [tenant-admin-guide.md](tenant-admin-guide.md).

## What is validated and what is preview
Automated tests in the repository cover tenant isolation, the apply guard, the audit hash chain, secret redaction, state
key derivation, AWS adapter rendering against mock plans and the console components. No cloud account has been used yet.

| Area | Status in v0.1.0-pilot |
|---|---|
| AWS adapter | Pilot cloud. Shown as **Preview** (`validated: false`) until you complete the [validation checklist](../pilot/validation-checklist.md) in a sandbox account |
| Azure, GCP adapters | Preview, mock validation only |
| VMware, IBM Cloud, Oracle Cloud | Not available. Planned in that order after Azure and GCP |
| Snowflake connector | Preview, tested against a fake client only |
| ServiceNow integration | Preview, tested against a fake client only |
| Bundled Elasticsearch and Kibana | Pilot only. One node, no high availability, 30-day trial license |
| DataObs views (quality, lineage, pipelines) | Hidden in the console until a DataObs backend is configured |

The code and the original spec differ in places. The differences are listed in
[../architecture/known-differences-from-spec.md](../architecture/known-differences-from-spec.md), and the limits that
affect you in [known-limitations.md](known-limitations.md).

## Where to go next
[concepts.md](concepts.md), then the guide for your role, then [console-tour.md](console-tour.md). Architecture is in
[../architecture/overview.md](../architecture/overview.md).

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
