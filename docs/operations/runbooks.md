# DPE operator runbooks (v0.1.0-pilot)

Procedures for the people who run DPE. Install steps per mode are in `docs/install/kubernetes.md`, `compose.md` and
`vm.md`. This file covers what you do after DPE is installed. Run commands from the repository root or the equivalent
path in your install. Never put a secret value on a command line you keep in shell history, in a ticket or in a log.

## Components

| Component | Image or process | Purpose |
|---|---|---|
| API | `dpe-api` (`uvicorn dpe_api.app:app`) | REST API v1 |
| Console | `dpe-frontend` | React console |
| Worker | `dpe-worker` | Runs plan, apply, destroy and drift jobs from the database queue |
| Scheduled worker | `dpe-scheduled-worker` (`python -m dpe_worker.scheduled_main`) | Access grants, revokes, sweeps, incident clearance |
| PostgreSQL 16 | external | State of DPE itself, queue, audit |
| Elasticsearch and Kibana 9.6+ | external | Observability backend |

Images are tagged with the semantic version and the short Git SHA. `latest` is never used.

Health endpoints, both unauthenticated and free of tenant data:

- `GET /healthz`: the process is alive.
- `GET /readyz`: the database is reachable and migrations are at head.

## Start and stop

Order matters. Start the database first, then apply migrations, then the API and workers, then the console.
Stop in reverse order. Stop workers before the database so that no run is cut off mid-apply.

Before stopping the workers, check the run list in the console for runs in `running`. Wait for them to finish. A run
interrupted during `terraform apply` ends in `needs_review` and is never retried automatically. Follow
[../pilot/runbook-rollback-teardown.md](../pilot/runbook-rollback-teardown.md), section B.

| Mode | Start | Stop |
|---|---|---|
| Kubernetes (Helm) | `helm upgrade --install dpe helm/dpe -f values.yaml` | `kubectl scale deploy -l app.kubernetes.io/instance=dpe --replicas=0` (workers first) |
| docker-compose | `docker compose up -d` | `docker compose stop worker scheduled-worker api frontend` |
| VM (systemd) | `systemctl start dpe-api dpe-worker dpe-scheduled-worker` | `systemctl stop dpe-scheduled-worker dpe-worker dpe-api` |

Unit, service and chart names above follow the install guides. If your install names them differently, use those names.

After start: `curl -fsS https://<DPE_API_HOST>/readyz` returns 200.

## Migrations

Migrations are Alembic, forward-only, in `migrations/`. There is no downgrade path.

1. Back up the database (next section).
2. Stop the API and workers (or run the migration job before rolling them out).
3. Apply:

   ```bash
   DPE_DATABASE_URL=<DATABASE_URL> alembic -c migrations/alembic.ini upgrade head
   ```

4. Confirm exactly one head: `alembic -c migrations/alembic.ini heads`.
5. Start the API and workers. `GET /readyz` returns 200 when the database is at head.

If a migration fails, do not edit it. Restore the backup, report the failure with the revision id and the error text,
and wait for a fixed release.

## Backups

Back up two things.

1. **DPE's PostgreSQL database.** It holds tenants, Blueprints, runs, approvals, queue and the audit chain.

   ```bash
   pg_dump --format=custom --file=dpe-$(date +%Y%m%d-%H%M).dump "$DPE_DATABASE_URL"
   ```

   Run it at least daily and before every migration. Store dumps encrypted, outside the DPE host. Keep a point in time
   recovery option if your PostgreSQL service offers it. Test a restore into an empty database once before the pilot:

   ```bash
   createdb dpe_restore_test && pg_restore --no-owner --dbname=dpe_restore_test dpe-<STAMP>.dump
   ```

2. **Terraform state.** It lives in each tenant's own S3 bucket, which is versioned. The tenant owns that backup.
   Confirm versioning is on (the bootstrap module enables it).

DPE host files are otherwise disposable: configuration comes from environment variables, Helm values or Ansible
variables, which you keep in your own version control without secret values.

To restore: stop the API and workers, restore the dump into the database, run migrations to head, start the workers,
then start the API. Check runs that were `running` at the time of the backup and treat them as `needs_review`.

## Bundled Elasticsearch and Kibana (pilot only)
Applies only when the pilot bundled cluster is installed. A customer-supplied cluster is backed up by its owner.
### Backup and snapshot
1. Register a snapshot repository on a mounted volume (`path.repo`) or object storage, then take a snapshot on a schedule
   (at least daily) with a snapshot lifecycle policy. Use the DPE API key's owner or the `elastic` user from your password manager.
2. Also back up the data volume (`dpe-es-data` in compose, the Elasticsearch PersistentVolumeClaim in Kubernetes, `/var/lib/elasticsearch` on a VM) while the node is stopped.
3. Restore test once before the pilot: restore the latest snapshot into a scratch cluster and check that `dataobs-<tenant>-*` data streams and the Kibana saved objects are there.
### Trial expiry
After 30 days the license falls back to Basic. Alerting, SLO and anomaly detection turn off, `GET /v1/observability/status` shows `license_expired` or `license_basic` in `capability_reasons`, and the console shows a banner. Data and dashboards stay. Move to a cluster with a subscription (external mode) or accept the reduced features. Do not try to restart the trial.
### Credential rotation
Rotate the bundled `elastic` and `kibana_system` passwords and the DPE API key by deleting the generated credentials and re-running the install step (compose: remove the `dpe-es-secrets` and `dpe-elastic-creds` volumes and run the profile again; Helm: delete the credential Secrets and upgrade; VM: delete the `.cred` files and re-run the play). Check `GET /v1/observability/status` is `ok`.
Kibana signal token (per tenant): create or rotate it with `python -m dpe_obs.signal_token_cli create --tenant <id> --target k8s-secret|file|systemd-creds ...` (add `--rotate` to replace; see the install guide for your mode), restart the API and worker, then run `python -m dpe_obs.setup_cli --tenant-id <id> --rules`. Until then Kibana sends the old token and DPE returns 401. Bundled mode reads it with the `platform-file` backend from `DPE_PLATFORM_SECRETS_DIR`; external mode defaults to `aws-secretsmanager`. The license capability table is strict for the pilot and is to be confirmed against Elastic's subscription matrix before production.
### Recovering a bundled node
If the node does not start, check disk space, `vm.max_map_count` and the heap setting first. If the data is damaged, stop Elasticsearch, restore the data volume or the latest snapshot, start it, then run `python -m dpe_obs.setup_cli --tenant-id <id> --rules` for each tenant. Telemetry sent while the node was down is lost unless the collector queue held it.
## Log locations

DPE processes log to standard output and standard error. Where that ends up depends on the mode.

| Mode | Where to read |
|---|---|
| Kubernetes | `kubectl logs deploy/<NAME>` and your cluster log pipeline |
| docker-compose | `docker compose logs <SERVICE>` (Docker's json-file driver, on the host) |
| VM (systemd) | `journalctl -u dpe-api`, `-u dpe-worker`, `-u dpe-scheduled-worker` |

Other places:

- **Run logs** (redacted Terraform output per run): `GET /v1/deployments/<RUN_ID>/logs` and the console run page. They
  are stored in the database. Workers write job working directories under `/work/{tenant}/{project}/{environment}/{run}`
  (set by `DPE_WORK_ROOT`), which you can clear for terminal runs.
- **Audit trail:** `GET /v1/audit/events`, scoped to the caller's tenant.
- **Observability:** Elasticsearch and Kibana, in the tenant's space.
- **Cloud side:** CloudTrail in the tenant's AWS account shows what the deployer role did.

Logs are redacted before they are written, but treat them as sensitive. Do not attach unredacted logs to tickets.

## Verify the audit chain

Read-only check that a tenant's audit events have no broken link. It uses the same tenant-bound repository path the API
uses. Run it on a host that has `DPE_DATABASE_URL` set.

```bash
PYTHONPATH=src python3 - <<'PY'
import os
from dpe.tenancy import Role, TenantContext
from dpe_store.postgres import PostgresRepository

repo = PostgresRepository(os.environ["DPE_DATABASE_URL"])
ctx = TenantContext(tenant_id="<TENANT_ID>", user_id="operator-audit-check", role=Role.viewer)
broken = repo.for_tenant(ctx).audit.first_broken_link()
print("audit chain intact" if broken is None else f"first broken link at seq {broken}")
repo.dispose()
PY
```

A broken link is a security incident. Follow "Incident handling" below.

## Incident handling

Severity guide for the pilot:

| Severity | Examples | Target first response |
|---|---|---|
| 1 | Suspected cross-tenant data exposure, leaked secret, broken audit chain, an unexpected change in a cloud account | Immediately |
| 2 | Apply stuck or `needs_review`, API down, database unreachable | 1 hour |
| 3 | Degraded observability, a failed drift run, a single failed plan | Next business day |

Steps:

1. **Contain.** For a suspected tenant leak or compromised token, suspend the tenant (`POST /v1/tenants/<ID>/suspend`).
   A suspended tenant is read-only. Revoke or rotate the credentials involved (next section).
2. **Preserve.** Do not delete anything. Take a database backup. Export the tenant's audit events and the relevant run
   logs. Note the time range and run ids.
3. **Assess.** Use the audit trail to see who did what. Use CloudTrail for the cloud account. Check
   `first_broken_link` for the tenant.
4. **Fix cloud state.** Follow [../pilot/runbook-rollback-teardown.md](../pilot/runbook-rollback-teardown.md). Never fix
   by running Terraform from an agent session. Use the plan, approve and apply path.
5. **Recover.** Reinstate the tenant only after the cause is closed.
6. **Record.** Write down timeline, cause, impact and actions. Report a vulnerability as described in `SECURITY.md`.

Product incidents raised by observability (alerts through the signed webhook) appear in the console incident list.
Analysis and remediation proposals there are suggestions. A remediation becomes a normal Blueprint change that goes
through plan, approval and apply.

## Night_Shift

Night_Shift triages incidents outside business hours, queues low-risk runbooks under a standing approval, escalates
everything else to the on-call user, and writes a handover report at the end of each shift.

To turn it on:

1. Set `DPE_NIGHTSHIFT_ENABLED=true` (and optionally `DPE_NIGHTSHIFT_TICK_SECONDS`, default 60) for the scheduled
   worker and the worker (see the install guide of your mode). Restart both.
2. Enable it per tenant in the tenant setting `night_shift`:
   `{"enabled": true, "timezone": "Europe/Berlin", "business_start": "09:00", "business_end": "17:00", "business_days": [0, 1, 2, 3, 4]}`
   (Monday is 0). A missing or disabled setting means off. An invalid value is counted as a Night_Shift error for that
   tenant.
3. Create an on-call schedule and a notification channel subscribed to `incident.opened`. Approvers create standing
   approvals for the runbooks they allow.

When nothing is triaged, check that:

- the scheduled worker log has no `night shift failed for tenant <id>: <ExceptionType>` lines. An invalid
  `night_shift` setting shows as `ValidationError` or `ZoneInfoNotFoundError`;
- the current time is outside the tenant's business hours in its time zone;
- the incident is `open` and has no triage record yet. Each incident is triaged once;
- escalations reach a person: a missing channel adds the pending decision "notification failed, contact them
  directly" to the handover.

Runbook jobs appear as apply runs with the incident id. Without a configured runbook executor they fail with
`runbook_executor_unavailable`. Handle the incident by hand. A job that fails with `standing_approval_invalid` had
an approval that expired or changed scope before the worker picked it up.

## Secret rotation

Rotate on a schedule (at least every 90 days), after any suspected exposure, and when a person with access leaves.
After each rotation, run the check named in the last column.

| Secret | How to rotate | Check |
|---|---|---|
| Cloud connection credentials (JSON of session variables in the secret store) | Write a new secret version from a fresh `sts assume-role`. The `SecretRef` name stays the same. For the pilot, repeat before every plan, apply and destroy | `POST /v1/connections/<ID>/verify` (scope and backend check only) |
| External id of the deployer role | Change it in the secret store and in the role's trust policy at the same time | Connection verify |
| DPE database password | Change the role's password in PostgreSQL, update the secret that supplies `DPE_DATABASE_URL`, restart API and workers | `GET /readyz` |
| Static API tokens (`DPE_API_USERS`) | Issue new tokens (stored hashed), update the setting, restart the API, remove old tokens | Old token returns 401 |
| OIDC client settings | Rotate in the identity provider. The console client is public, so no client secret exists. If you change the audience, update the tenant's `oidc_audience` | Sign in, `GET /v1/me` |
| Bundled Elasticsearch passwords, DPE API key and Kibana signal token | See "Bundled Elasticsearch and Kibana (pilot only)" | `GET /v1/observability/status` is `ok` |
| Elasticsearch service credential | Create a new key, update the `SecretRef` target, delete the old key | `GET /v1/observability/status` is `ok` |
| Webhook HMAC secret (per tenant) | Update the secret behind the tenant's `SecretRef` and the sender's configuration in the same window | Send a signed test event. A bad signature must return 401 |
| ServiceNow, Snowflake and notification credentials | Update the secret behind each `SecretRef` | Use the integration's test action |

Rules: rotate by changing the value behind an existing `SecretRef` whenever possible. Do not paste a new secret into the
console, API request bodies, tickets, chat or a file in the repository. If a secret value reached any of those, treat it
as exposed and rotate it again.

## Routine checks

- Daily: `GET /readyz`, queue depth (runs in `queued` for more than a few minutes), failed runs, backup job result.
- Weekly: audit chain check per tenant, disk use on the database and the Elasticsearch cluster, CloudTrail review for
  the deployer role.
- Before a release: backup, read the release notes, migrate, run the validation checklist subset that applies.
