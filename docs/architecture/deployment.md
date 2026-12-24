# Deployment architecture

DPE runs in three install modes from the same four images (or, on VMs, the same Python release): API, frontend, worker
and scheduled worker. This page compares the modes and explains the choices that cut across them. The step-by-step
guides are [Kubernetes](../install/kubernetes.md), [docker-compose](../install/compose.md) and
[self-managed VMs](../install/vm.md). Operations are in [../operations/runbooks.md](../operations/runbooks.md).

## The three install modes

| | Kubernetes (Helm) | Single host (docker-compose) | Self-managed VMs |
|---|---|---|---|
| Where | `helm/dpe` | `deploy/compose/docker-compose.yml` | `ansible/roles/dpe`, playbook `ansible/dpe.yml` |
| Processes | Deployments `api` (2 replicas), `frontend` (2), `worker` (1), `scheduled-worker` (1) | Services `api`, `frontend`, `worker`, `scheduled-worker`, one-shot `migrations` | systemd units `dpe-api`, `dpe-worker`, `dpe-scheduled-worker`, one-shot `dpe-migrate`, Nginx for the console |
| PostgreSQL | External, URL from a Secret reference | External; bundled `postgres` service under profile `evaluation` | External; the password is a `systemd-creds` encrypted credential |
| Migrations | Helm pre-install and pre-upgrade hook Job (`alembic upgrade head`) | `migrations` service | `dpe-migrate` unit |
| Bundled Elasticsearch and Kibana | Values `elasticsearch.bundled.*` | Profile `bundled-elastic` (9.6.0 images, pinned by digest) | Role `ansible/roles/dpe_elastic` |
| Platforms | Kubernetes with the `restricted` Pod Security Standard | Linux host with Docker Compose v2.20 or later | RHEL 9 (and compatible) or Ubuntu 24.04 LTS, Python 3.11 or later |
| Upgrade and rollback | `helm upgrade`, `helm rollback` | Pull new tags, restart | Release directories under `/opt/dpe/releases/<version>/`, symlinks `current` and `previous` |

Common properties:

- Every container runs non-root with a read-only root filesystem, all capabilities dropped and `no-new-privileges`.
  The worker writes only to its work volume (`/work`) and `/tmp`.
- Images are tagged `<version>` and `<version>-<short git sha>`. `latest` is never used. The version is the `VERSION`
  file (`0.1.0-alpha.1`). The release name `v0.1.0-pilot` is not a package version.
- The API serves `GET /healthz` (liveness) and `GET /readyz` (database reachable, migrations at head).
- Settings are environment variables documented in `.env.example`. Values are settings or secret references, never
  secrets. See [ADR 0009](decisions/0009-python-3-11-floor.md) for the Python floor and why Ubuntu 22.04 is not
  supported in the pilot.
- A deployment needs PostgreSQL, a Terraform or OpenTofu binary in the worker image or host (`DPE_TERRAFORM_BIN`), and
  outbound HTTPS from the workers to the customer cloud APIs.

## Elasticsearch and Kibana: bundled or external

DPE requires Elasticsearch and Kibana 9.6 or later. Older versions report `unsupported_version` on
`GET /v1/observability/status`. `DPE_ELASTICSEARCH_MODE` selects the mode.

| | `external` (default, production) | `bundled` (pilot only) |
|---|---|---|
| Who runs it | The customer | The DPE install |
| Endpoints | `DPE_ELASTICSEARCH_URL` and `DPE_KIBANA_URL`, https unless `DPE_DEV_MODE=true` | Created by the install, CA in `DPE_ELASTICSEARCH_CA_BUNDLE` |
| API key | Name of the variable that holds it (`DPE_ELASTICSEARCH_API_KEY_ENV`) or a file (`DPE_ELASTICSEARCH_API_KEY_FILE`) | Created by the bootstrap |
| Signal token backend default | `aws-secretsmanager` | `platform-file` |
| License | Customer's own | 30-day Elastic trial, started only when `DPE_ELASTIC_START_TRIAL=true` (compose) or `elasticsearch.bundled.trial.start` (Helm). After it ends the cluster is on Basic: alerting, SLO and anomaly detection turn off |
| Sizing and availability | Customer's | One node, no replicas, no high availability |

The bundled stack has not been validated on a real Kubernetes cluster or a systemd host yet. The compose path ran
against the real 9.6.0 images ([release notes](../release/0.1.0-pilot.md)). Do not use the bundled stack for
production data.

Per tenant, `python -m dpe_obs.setup_cli --tenant-id <id>` creates the index templates, the Kibana space, roles and
role mapping. Alert rules call back to DPE at `DPE_PUBLIC_URL`. `DPE_OBSERVABILITY_BACKEND` is `elasticsearch` for the
pilot; DataObs plugs in behind the same gateway later
([ADR 0003](decisions/0003-elasticsearch-direct-observability.md)).

## State backends

A state backend says where an environment's Terraform state and lock live. `PUT /v1/environments/{id}/state-backend`
configures it, `POST /v1/state-backends/{id}/verify` checks it, and plan, apply and destroy return
`409 state_backend_not_active` until it is `active`. The configuration holds bucket, table and workspace names, never a
secret.

| Strategy | Meaning | Status on `poc` |
|---|---|---|
| `tenant_account` (default) | State in an S3 bucket and a DynamoDB lock table in the tenant's account, reached by role assumption. State key `tenants/{tenant}/projects/{project}/envs/{environment}` | Implemented for AWS. Create the bucket and table with `terraform/aws/modules/state_bootstrap` ([../pilot/state-bootstrap.md](../pilot/state-bootstrap.md)). Not yet run against a real account |
| `tfc_workspace` | The tenant's own HCP Terraform or Terraform Enterprise workspace | The strategy class exists in `dpe_state`, but the worker wires no client for it, so it cannot run |
| `platform_managed` | State held by DPE | Allowed only with `DPE_DEV_MODE=true` or a PoC tenant. The worker wires no client for it |

Rationale: [ADR 0002](decisions/0002-tenant-account-terraform-state.md).

## Scaling notes

- **API.** Stateless. Run several replicas behind a load balancer (the chart defaults to 2). Three pieces of state live
  in each API process: the sign-in rate limit per address, the TOTP replay guard and the signing key caches. With N
  replicas the per-address limit is N times higher. The per-account failure counter and lockout are stored in
  PostgreSQL and hold regardless of the replica count. Set `DPE_TRUSTED_PROXIES` to the ingress address range so
  clients do not share one limit bucket.
- **Workers.** Add worker processes to run more jobs at once. Workers claim jobs with `FOR UPDATE SKIP LOCKED`,
  heartbeat while running, retry with backoff, and recover stale jobs. Give each process its own `DPE_WORKER_ID`.
  One job runs in one isolated process with one role in one account. Concurrency is limited by Terraform provider
  load and the tenant's own API limits, not by DPE.
- **Scheduled worker.** One instance per install is the supported shape (the chart runs 1). `DPE_WORKER_RUN_SCHEDULED=true`
  runs the same tasks inside one worker process instead.
- **PostgreSQL.** It carries both the data and the job queue. Size connections for API replicas plus workers. Back up
  the database and the Terraform state; nothing else needs backup.
- **Elasticsearch.** Production uses a customer cluster sized for the tenants' telemetry. The bundled single node is
  for the pilot.
- **Ordering of upgrades.** Run `alembic -c migrations/alembic.ini upgrade head` before the new API and workers start.
  Migrations are forward-only; back up first.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
