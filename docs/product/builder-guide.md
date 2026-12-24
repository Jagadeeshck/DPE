# Builder guide
For users with the **builder** role or higher. Builders create and change platforms. They cannot approve their own
change if separation of duties is on, and they never apply without an approval.

## From idea to running platform
1. **Build** opens the wizard: project, environment and account, state backend, components, requirements, review. An
   admin must have set up a connection, account and state backend first ([tenant-admin-guide.md](tenant-admin-guide.md)).
2. Choose components. Providers show **Preview** until validated. AWS is the pilot cloud. Search and observability are
   self-managed, and streaming, RDS, object storage and compute are managed. Networking is private by default. A public
   flag works only when policies pass.
3. **Review** shows the Blueprint JSON. Saving creates an immutable version (`POST /v1/blueprints`, history at
   `GET /v1/blueprints/{id}/versions`). Validation (`POST /v1/blueprints/validate`) and policy evaluation
   (`POST /v1/policies/evaluate`) show problems with a rule id and a fix.
4. **Plan** (`POST /v1/deployments/plan`) queues a worker job. Follow it on the run page (`GET /v1/deployments/{id}`,
   `/logs`). It shows resources to add, change and destroy, the cost estimate and the policy results. Logs are redacted.
   You can cancel a run (`POST /v1/deployments/{id}/cancel`).
5. An approver approves or rejects the plan ([approver-guide.md](approver-guide.md)).
6. **Apply** (`POST /v1/deployments/apply`) is accepted only for an approved plan of the same Blueprint version. If you
   save a new version after planning, plan again. Destroy (`POST /v1/deployments/destroy`) needs its own approval.
A production apply or destroy without a change request creates one implicitly, so evidence is always recorded.

## Promotion
Environments follow the project's promotion path (`/v1/projects/{id}/promotion-path`). When the profile requires an
applied predecessor, a Blueprint can apply in production only if the previous environment applied the same content
(same fingerprint). Version numbers are per environment and are not compared. Environment-specific sizing overrides are
not supported yet, so a production Blueprint that differs from what dev applied is blocked.

## Day-2 changes
`POST /v1/environments/{id}/day2-changes` handles `scale`, `config_change`, `upgrade` and `destroy` as ordinary changes. The
first three create Blueprint version N+1 and a plan. All go through policy, approval and apply.

## Monitoring
**Monitor** shows the resource inventory with health, a resource page with metrics, logs and traces, and streams. Data comes
through the gateway with your tenant filter. Pipelines, quality and lineage show a notice because the Elasticsearch
backend does not offer them (`GET /v1/observability/status` reports the capabilities). A banner appears about the bundled
trial license when it applies. You can register existing infrastructure in the inventory with a secret reference.

## Incidents
**Incidents** lists them (`GET /v1/incidents`) with states open, acknowledged, cleared and resolved.
1. Open an incident and run **Analyze** (`POST /v1/incidents/{id}/analyze`). Evidence is read through the gateway. If the
   gateway is degraded you get no causes, never invented ones.
2. Ask for remediation proposals (`POST /v1/incidents/{id}/remediations`). Proposals are Blueprint diffs. Nothing is applied.
3. **Select** one (`.../remediations/{remediation_id}/select`). DPE creates Blueprint version N+1 and a plan linked to the
   incident. Conflicts return `remediation_stale`, `remediation_already_selected` or `account_mismatch`.
4. Approve and apply as for any change. After the observation window (default 900 seconds, tenant setting
   `incident_observation_window_seconds`), `POST /v1/incidents/{id}/evaluate-clearance` records clearance if the resource is
   healthy. Unknown evidence never changes the state.

## Access requests (Snowflake and other platforms)
**Connectors** shows the catalog. **Request access** asks for a platform, access mode (read, write, read_write), scope,
duration and justification (`POST /v1/access-requests`). Policies are evaluated and an approver decides. Follow it under
**Requests**. A rejection arrives as a notice (`/v1/access-notices`). **Grants** lists active grants, and you can ask to
revoke one (`POST /v1/access-requests/{id}/revoke`). Write access to production platforms is refused unless the
environment's profile sets `allow_external_write`. The Snowflake connector is Preview.

## Delivery and SRE pages
The Delivery and SRE pages read pipeline runs, DORA metrics, security findings and SLOs from the control plane. Without a
configured Elasticsearch endpoint they show "no data". You can import a scanner report with
`POST /v1/security/findings/import`. See [known-limitations.md](known-limitations.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
