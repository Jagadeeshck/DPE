# DPE architecture overview

This page describes DPE v0.1.0-pilot (`VERSION` 0.1.0-alpha.1) as built on the `poc` branch. DPE is proprietary
software owned by KJC InfoTech Limited. Where the code and the original spec differ, this documentation follows the
code and lists the difference in [Known differences from the spec](known-differences-from-spec.md).

DPE is a multi-tenant platform that provisions, monitors, analyzes and fixes data platforms in cloud accounts that
the customer owns. One control plane serves many tenants. Nothing changes in a customer cloud account without a plan,
an approval and an apply, and agents never apply.

## Reading order

| Page | Content |
|---|---|
| [components.md](components.md) | One section per package: responsibility, interfaces, owner |
| [tenancy.md](tenancy.md) | Tenant model, row-level security, 404 rule, suspended tenants |
| [security.md](security.md) | Realms, roles, secrets, audit chain, plan-approve-apply |
| [deployment.md](deployment.md) | The three install modes, Elasticsearch modes, state backends, scaling |
| [data-flows.md](data-flows.md) | Sequence diagrams of the main flows |
| [known-differences-from-spec.md](known-differences-from-spec.md) | Where the code differs from the spec |
| [decisions/README.md](decisions/README.md) | Architecture decision records |

## System context

The people and systems around DPE. Customer cloud accounts, identity providers, Snowflake and ServiceNow belong to
the customer. In the pilot only AWS is a target cloud that DPE is validated against (the adapter reports
`validated: false` until the sandbox checklist in [../pilot/validation-checklist.md](../pilot/validation-checklist.md)
passes).

```mermaid
flowchart LR
    user["Tenant users<br/>viewer, builder, approver, admin"]
    op["Platform operator"]
    dpe["DPE<br/>console, control plane API, workers"]
    idp["Customer identity providers<br/>OIDC issuers, JWT issuers"]
    cloud["Customer cloud accounts<br/>AWS pilot, Azure and GCP preview"]
    es["Elasticsearch and Kibana 9.6 or later<br/>bundled (pilot) or customer-supplied"]
    snow["Snowflake<br/>external platform (preview)"]
    sn["ServiceNow<br/>change tickets (preview)"]
    ci["CI/CD and scanners<br/>signed webhooks"]
    user -->|HTTPS| dpe
    op -->|HTTPS, platform realm| dpe
    dpe -->|verify tokens, discovery, JWKS| idp
    dpe -->|assume role, Terraform plan and apply| cloud
    dpe -->|index, query, alert rules| es
    es -->|alert signal| dpe
    dpe -->|governed access grants| snow
    dpe -->|create and read change tickets| sn
    ci -->|HMAC-signed events| dpe
```

## Containers

DPE ships four images: `dpe-api`, `dpe-frontend`, `dpe-worker` and `dpe-scheduled-worker`. PostgreSQL is external in
Kubernetes and VM installs; docker-compose can start one for evaluation. The same code runs in all three install
modes ([deployment.md](deployment.md)).

```mermaid
flowchart TB
    subgraph browser["Browser"]
        console["Console<br/>React and Vite, dpe-frontend"]
    end
    subgraph dpe["DPE control plane"]
        api["API<br/>FastAPI, dpe-api<br/>authn, RBAC, tenant context, governance"]
        worker["Worker<br/>dpe-worker<br/>Terraform jobs, verification"]
        sched["Scheduled worker<br/>dpe-scheduled-worker<br/>grants, revokes, sweeps, clearance, alert catch-up"]
        mig["Migrations<br/>Alembic, one-shot"]
    end
    pg[("PostgreSQL<br/>tenant_id on every row, RLS<br/>job queue table")]
    subgraph obs["Observability"]
        esk["Elasticsearch and Kibana 9.6+<br/>dataobs-tenant-* indices, one Kibana space per tenant"]
    end
    secrets["Secret backends<br/>aws-secretsmanager, platform-file, env (dev only)"]
    subgraph ext["Customer and third-party systems"]
        cloud["Customer cloud accounts<br/>role assumption, tenant-account Terraform state"]
        idp["Identity providers"]
        snow["Snowflake"]
        sn["ServiceNow"]
    end
    console -->|"/api/ proxied by nginx"| api
    api --> pg
    api -->|tenant-scoped queries| esk
    api -->|resolve references in jobs only| secrets
    api --> idp
    api -->|ticket API| sn
    worker -->|"claim jobs (SKIP LOCKED)"| pg
    worker --> secrets
    worker -->|STS AssumeRole, Terraform| cloud
    sched --> pg
    sched -->|grant and revoke| snow
    sched -->|pull alerts| esk
    sched --> secrets
    esk -->|signal webhook| api
    mig --> pg
```

How the pieces fit:

- The console never calls Elasticsearch, Kibana or a cloud API. It talks only to the API.
- The API validates input, derives the tenant context from the credential, evaluates policy and governance, writes
  the audit event, and queues work. It never runs Terraform and never runs connector code.
- The worker claims jobs from the `jobs` table with `SELECT ... FOR UPDATE SKIP LOCKED` and runs Terraform in an
  isolated child process, in `/work/{tenant}/{project}/{environment}/{run}`, with credentials for one role in one
  account.
- The scheduled worker runs the tasks that are not run-based: access grants and revokes, expiry and review sweeps,
  incident clearance, governance catch-up and the Kibana alert catch-up poll.
- Elasticsearch and Kibana hold tenant telemetry and alert rules. In the pilot they are used directly. DataObs
  can be added later behind the same gateway ([decisions/0003-elasticsearch-direct-observability.md](decisions/0003-elasticsearch-direct-observability.md)).

## What is validated and what is preview

See the [release notes](../release/0.1.0-pilot.md) for the authoritative list. In short: tenant isolation, the apply
guard, the audit chain, secret handling, state key derivation and AWS rendering are covered by automated tests. The
AWS adapter, Snowflake, ServiceNow, Azure and GCP are not validated against real accounts. Cloud order after the
pilot: Azure, GCP, VMware, IBM Cloud, Oracle Cloud ([decisions/0006-cloud-order.md](decisions/0006-cloud-order.md)).

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
