# Sandbox validation checklist

Run in the AWS sandbox account with at least two tenants (A is the pilot tenant, B is a second tenant used only for
isolation). Mark each box and write the date, the tester and the evidence (run id, screenshot or audit event id).
A line that fails blocks the release from being marked validated. Record the failure and open an issue.

Date: ____  Tester: ____  DPE build: `0.1.0-pilot` / commit ____  AWS account (last 4 digits only): ____

## 1. Sign-in

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 1.1 | OIDC sign-in works for an admin, an approver and a viewer | [ ] | [ ] | |
| 1.2 | `GET /v1/me` shows the expected tenant, role and memberships | [ ] | [ ] | |
| 1.3 | A request with no token returns 401 | [ ] | [ ] | |
| 1.4 | An ID token (not an access token) is rejected | [ ] | [ ] | |
| 1.5 | The viewer cannot create a connection, plan or approve, and a builder cannot approve (403) | [ ] | [ ] | |
| 1.6 | `DPE_API_ALLOW_UNAUTHENTICATED_DEV` is `false` | [ ] | [ ] | |

## 2. Tenant isolation

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 2.1 | Tenant B reads a tenant A project, environment, blueprint, run and connection by id: each returns 404 | [ ] | [ ] | |
| 2.2 | Tenant B updates and deletes tenant A resources: 404, and A's data is unchanged | [ ] | [ ] | |
| 2.3 | A body or path `tenant_id` that differs from the credential's tenant returns 403 | [ ] | [ ] | |
| 2.4 | Tenant B's audit, quota and usage reads show only B's data | [ ] | [ ] | |
| 2.5 | Tenant B in Kibana sees only `dataobs-<B>-*` style indices and cannot see A's data | [ ] | [ ] | |
| 2.6 | A suspended tenant cannot write (non-GET returns 403) and can still read | [ ] | [ ] | |
| 2.7 | Tenant A's account cannot be bound to tenant B's environment (rejected) | [ ] | [ ] | |

## 3. Governance

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 3.1 | A policy with a blocking failure prevents approval and names the rule id and remediation | [ ] | [ ] | |
| 3.2 | Apply without an approval is refused | [ ] | [ ] | |
| 3.3 | Apply after changing the Blueprint version since the plan is refused | [ ] | [ ] | |
| 3.4 | With separation of duties on, the requester cannot approve their own plan | [ ] | [ ] | |
| 3.5 | With two required approvers, one approval is not enough | [ ] | [ ] | |
| 3.6 | A freeze or a closed change window blocks apply | [ ] | [ ] | |
| 3.7 | Destroy with only an `apply` approval is refused. A `destroy` approval is required | [ ] | [ ] | |
| 3.8 | A terminal run cannot be modified | [ ] | [ ] | |

## 4. AWS apply

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 4.1 | Connection and account verify `active`. State backend is bound with `PUT /v1/environments/<ID>/state-backend` and `active` after `POST /v1/state-backends/<ID>/verify` (guide step 4) | [ ] | [ ] | |
| 4.2 | A role ARN in another account than the registered account fails verification with `account_mismatch`. Also confirm manually that `aws sts get-caller-identity` with the DPE role returns an `Account` equal to the registered account id, before the first plan | [ ] | [ ] | |
| 4.2a | The worker runs as `python -m dpe_worker`, and plan, apply and destroy return `409 state_backend_not_active` while the backend is not active | [ ] | [ ] | |
| 4.3 | Plan shows only the expected resources | [ ] | [ ] | |
| 4.4 | Apply succeeds and state appears under `tenants/<TENANT_ID>/projects/<PROJECT_ID>/envs/<ENVIRONMENT_ID>` | [ ] | [ ] | |
| 4.5 | Every taggable resource has `dpe_tenant`, `dpe_project`, `dpe_environment` | [ ] | [ ] | |
| 4.6 | The bucket blocks public access and is encrypted. RDS is not publicly accessible and is encrypted | [ ] | [ ] | |
| 4.7 | No secret value appears in run logs, API responses or the audit trail | [ ] | [ ] | |
| 4.8 | Destroy with a destroy approval removes every resource, and the account is clean afterwards | [ ] | [ ] | |

## 5. Observability (Elasticsearch and Kibana 9.6)

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 5.1 | `GET /v1/observability/status` shows `backend: elasticsearch`, version 9.6 or later, `status: ok` | [ ] | [ ] | |
| 5.2 | A cluster below 9.6 reports `unsupported_version` (optional negative test) | [ ] | [ ] | |
| 5.3 | Resource health, metrics and logs for the deployed environment show in the console | [ ] | [ ] | |
| 5.4 | The Kibana space for the tenant opens from the console and shows tenant data only | [ ] | [ ] | |
| 5.5 | A Kibana alert rule fires and creates an incident through the signed webhook | [ ] | [ ] | |
| 5.6 | A webhook with a bad signature returns 401 and writes a security audit event | [ ] | [ ] | |
| 5.7 | Data quality, lineage and pipeline views are hidden with a note | [ ] | [ ] | |
| 5.8 | `GET /v1/observability/status` shows the license: `type`, `status` and `expires_at` (bundled: `trial`, `active`) | [ ] | [ ] | |
| 5.9 | After an apply, the tenant's default alert rules exist in its Kibana space (or run `python -m dpe_obs.setup_cli --tenant-id <id> --rules`) | [ ] | [ ] | |
| 5.10 | On a Basic or expired license, `capability_reasons` names `license_basic` or `license_expired` and the console shows the notice | [ ] | [ ] | |

## 6. Drift

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 6.1 | Set `drift_schedule` (cron) in the environment's governance profile. After apply, change a resource tag in the AWS console and wait for the next scheduled run | [ ] | [ ] | |
| 6.2 | A drift finding is recorded for that resource | [ ] | [ ] | |
| 6.3 | Drift detection did not change the account (no apply happened) | [ ] | [ ] | |
| 6.4 | Reverting through a normal plan, approval and apply clears the finding | [ ] | [ ] | |

## 7. Audit and evidence

| # | Check | Pass | Fail | Evidence |
|---|---|---|---|---|
| 7.1 | `GET /v1/audit/events` lists connect, verify, plan, approve, apply and destroy with actor, action, resource and time | [ ] | [ ] | |
| 7.2 | The audit chain verifies for tenant A (no broken link, using the read-only check in `docs/operations/runbooks.md`) | [ ] | [ ] | |
| 7.3 | Tenant B cannot see tenant A's audit events | [ ] | [ ] | |
| 7.4 | An evidence bundle exists for the change request and lists approvals, policy results and run ids | [ ] | [ ] | |
| 7.5 | A raw secret value appears nowhere in the evidence bundle | [ ] | [ ] | |

## Result

- [ ] All lines pass. The AWS provider may be marked validated (`validated: true`) in the next release.
- [ ] One or more lines fail. List them with issue links: ____

Sign-off: ____  Date: ____
