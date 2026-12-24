# Pilot guide: connect, plan, approve, apply, observe, destroy

You run every step. Nothing in this guide is run by an agent, and `apply` and `destroy` are accepted only after an
approval of the matching type.

Each step shows the console action and the equivalent REST call (see `docs/contracts/rest-api-v1.yaml`). Set these in
your shell. The token is an OIDC access token for the tenant, obtained from your identity provider. Do not echo it.

```bash
export DPE_URL=https://<DPE_API_HOST>
# DPE_TOKEN holds the access token (set it from your IdP tooling, not from a file in the repository)
api() { curl -sS -H "Authorization: Bearer $DPE_TOKEN" -H 'Content-Type: application/json' "$@"; }
```

## 1. Sign in and check the tenant

- Console: sign in through your OIDC provider and confirm the tenant name in the header.
- API: `api $DPE_URL/v1/me` shows `tenant_id`, `role`, `tenant_status` and `memberships`.

Expected: `tenant_status` is `active` and your role is `admin` for the setup steps.

## 2. Create the project and environment

- Console: create a Workspace, a Project and an Environment (for example `pilot`).
- API: `POST /v1/workspaces`, `POST /v1/projects`, `POST /v1/environments`.

Note the project and environment ids.

## 3. Connect the AWS account
1. Create the role and the credentials value as described in [prerequisites.md](prerequisites.md).
2. Create the connection. It holds a reference to the secret and non-secret metadata only. `name` is required.
   The allowed `backend` values are `aws-secretsmanager`, `gcp-secretmanager`, `azure-keyvault` and `env`:
   ```bash
   api -X POST $DPE_URL/v1/connections -d '{
     "provider_id": "aws",
     "name": "pilot-sandbox",
     "secret_ref": {"backend": "aws-secretsmanager", "name": "<SECRET_NAME>", "scope": "<TENANT_ID>"},
     "metadata": {"region": "us-east-1"}
   }'
   ```
   A request that puts a password, token or key in `metadata` is refused with `PLAINTEXT_SECRET`.
   Secret names for `aws-secretsmanager` must live under `dpe/tenants/<TENANT_ID>/`, as `dpe/tenants/<TENANT_ID>/<name>`
   (no ARN, no `..`). Any other name is refused with `422 secret_name_not_in_tenant_namespace`. The worker reads the
   secret through the AWS Secrets Manager backend (`DPE_AWS_SECRETS_REGION`, optionally
   `DPE_AWS_SECRETS_READER_ROLE_ARN`). For role assumption, set `"auth_mode": "aws_assume_role"` and
   `"role_arn": "arn:aws:iam::<AWS_ACCOUNT_ID>:role/<ROLE_NAME>"` in `metadata`. The secret then holds the ExternalId
   only, and the worker assumes the role with its own identity for each job. The default `auth_mode` is `json_env`
   (the secret holds a JSON object of environment variables). `env` references work only with `DPE_DEV_MODE=true`.
3. Verify the connection **before** registering the account. The account call returns `409 connection_not_active`
   until the connection status is `active`:
   ```bash
   api -X POST $DPE_URL/v1/connections/<CONNECTION_ID>/verify
   ```
   With the job queue on (`DPE_DATABASE_URL` set), the call returns `202` and the record stays `pending` until the
   worker verifies it. Poll `GET /v1/connections/<CONNECTION_ID>` until the status is `active`. Verification checks the
   reference scope and the secret backend. With `aws_assume_role` it also assumes the role and reads the caller
   identity through STS. It fails with `account_mismatch` when the account in `role_arn` differs from the registered
   account, before any STS call. Status `active` means the credentials worked for that role.
4. Register the account (the sandbox account id, as a string) and bind the connection:
   ```bash
   api -X POST $DPE_URL/v1/accounts -d '{"provider_id":"aws","external_id":"<AWS_ACCOUNT_ID>","connection_id":"<CONNECTION_ID>"}'
   api -X POST $DPE_URL/v1/accounts/<ACCOUNT_ID>/verify
   ```
5. Bind the account to the environment in the console (environment settings).
6. **Manual check before the first plan (belt and braces).** Assume the DPE role yourself with the same credentials DPE
   will use and run `aws sts get-caller-identity`. Confirm the `Account` value equals `<AWS_ACCOUNT_ID>` and is the
   sandbox account. Do not plan if it differs. DPE also compares the credential account with the registered account in
   preflight and fails the run with `account_mismatch`, but keep this check.
## 4. Bootstrap state
Follow [state-bootstrap.md](state-bootstrap.md) if you have not yet.
Bind the state backend to the environment and verify it:
```bash
api -X PUT $DPE_URL/v1/environments/<ENVIRONMENT_ID>/state-backend -d '{
  "strategy": "tenant_account", "account_id": "<ACCOUNT_ID>",
  "config": {"bucket": "<STATE_BUCKET>", "lock_table": "dpe-terraform-locks", "region": "us-east-1"}}'
api -X POST $DPE_URL/v1/state-backends/<STATE_BACKEND_ID>/verify
api $DPE_URL/v1/environments/<ENVIRONMENT_ID>/state-backend
```
With the job queue on, verify returns `202` and the worker sets the status. Wait for `active`. Until then, plan, apply
and destroy return `409 state_backend_not_active`.
## 5. Verify
```bash
api -X POST $DPE_URL/v1/connections/<CONNECTION_ID>/verify
api -X POST $DPE_URL/v1/accounts/<ACCOUNT_ID>/verify
```
Expected: status `active` for each. With the job queue on, each call returns `202` and the worker sets the status, so
re-read the record. Account verification and state backend verification (access, lock and encryption) are done by the
worker. The state backend check is described in [state-bootstrap.md](state-bootstrap.md).
## 6. Create and validate the Blueprint

1. Copy `examples/pilot/aws/blueprint.json` and replace `<PROJECT_ID>`, `<ENVIRONMENT_ID>` and
   `<GLOBALLY_UNIQUE_BUCKET_NAME>` (use the same bucket name you put in the IAM policy).
2. Validate, then create version 1:

   ```bash
   api -X POST $DPE_URL/v1/blueprints/validate -d @blueprint.json
   api -X POST $DPE_URL/v1/blueprints -d @blueprint.json
   ```

   Console: the wizard (project, cloud, components, requirements, validation) builds the same document.

The example uses managed object storage and PostgreSQL, with private access by default. Do not set any
`*_public_access` flag. The database master password is created and held by AWS Secrets Manager (RDS managed), so no
password appears in the Blueprint.

## 7. Plan
Runs and verifications are executed by the worker: start it with `python -m dpe_worker` (settings come from the environment, see `.env.example`; `DPE_DATABASE_URL` is required).

With `aws_assume_role` the worker issues fresh credentials for each job. With `json_env`, refresh the credentials secret first if its session is older than about 45 minutes.

```bash
api -X POST $DPE_URL/v1/deployments/plan -d '{"blueprint_id":"<BLUEPRINT_ID>","blueprint_version":1,"account_id":"<ACCOUNT_ID>"}'
api $DPE_URL/v1/deployments/<PLAN_RUN_ID>
api $DPE_URL/v1/deployments/<PLAN_RUN_ID>/logs
```

Wait until the run is `succeeded`. Expect resources to add: a VPC, subnets, a security group, a DB subnet group, an RDS
instance and an S3 bucket with its encryption, versioning and public access block. Nothing to change or destroy on a
first run.

## 8. Review policy and cost

- Policy: `POST /v1/policies/evaluate` with the Blueprint, or read the policy results on the run in the console. A
  blocking failure returns the rule id and a remediation message and prevents approval. Fix the Blueprint, create a
  new version and plan again.
- Cost: read `outputs.cost_estimate` on the plan run (`GET /v1/deployments/<ID>`) or in the console. Confirm it matches what you expect for one
  `db.t3.micro` instance and one bucket. Reject the plan if it does not (`POST /v1/deployments/<ID>/reject`).
- Review the plan log for anything outside the pilot account, region or tags.

## 9. Approve

A user with the approver or admin role approves. If separation of duties is on, the requester cannot approve their own
plan. If the environment's governance profile requires N approvers, a change window, no freeze or a ticket, those
conditions must hold too.

```bash
api -X POST $DPE_URL/v1/deployments/<PLAN_RUN_ID>/approve -d '{"type":"apply","comment":"pilot"}'
```

## 10. Apply

With `json_env`, refresh credentials again if needed. The apply is accepted only if an approved `apply` approval references that plan
run and the Blueprint version equals the planned version.

```bash
api -X POST $DPE_URL/v1/deployments/apply -d '{"plan_run_id":"<PLAN_RUN_ID>","blueprint_version":1}'
api $DPE_URL/v1/deployments/<APPLY_RUN_ID>
```

Expected: the run reaches `succeeded` (RDS takes 5 to 15 minutes). If it ends `needs_review`, do not retry it. Follow
[runbook-rollback-teardown.md](runbook-rollback-teardown.md).

Confirm in the AWS console (read only) that the resources exist and carry the tags `dpe_tenant`, `dpe_project` and
`dpe_environment`, that the bucket blocks public access, and that the RDS instance is not publicly accessible.

## 11. Check observability

- Console: open the Observability pages. Resource health, metrics, logs and traces appear for the environment. With the
  Elasticsearch backend, data quality, lineage and pipeline views are hidden with a note. They arrive with DataObs.
- API: `GET /v1/observability/status` should show `backend: elasticsearch`, your cluster version and `status: ok`. With the
  bundled cluster it also shows `mode: bundled`, `pilot_only: true` and the license (`trial`, `active`, expiry date).
  After an apply, DPE registers the resources and creates the default alert rules for the tenant.
- Kibana: open the tenant's Kibana space. Confirm the tenant index pattern shows data and that you see no other
  tenant's indices. Confirm a Kibana alert rule exists and points at the signed DPE incident webhook.

## 12. Teardown with a destroy approval

Destroy needs its own approval of type `destroy`. An `apply` approval is not enough.

```bash
api -X POST $DPE_URL/v1/deployments/plan -d '{"blueprint_id":"<BLUEPRINT_ID>","blueprint_version":1,"account_id":"<ACCOUNT_ID>"}'
# Review the plan, then:
api -X POST $DPE_URL/v1/deployments/<PLAN_RUN_ID>/approve -d '{"type":"destroy","comment":"pilot teardown"}'
api -X POST $DPE_URL/v1/deployments/destroy -d '{"plan_run_id":"<PLAN_RUN_ID>","blueprint_version":1}'
```

In production-like governance profiles you also need the change request, window and ticket. After the run succeeds,
follow the cleanup list in [runbook-rollback-teardown.md](runbook-rollback-teardown.md). The RDS instance takes a final
snapshot named `<name>-final`. Delete it yourself when you no longer need it.

## 13. Complete the checklist

Fill in [validation-checklist.md](validation-checklist.md) with pass or fail for each line and keep it with the
evidence bundle.

## Notes on networking

The example network is private only: no internet gateway, no public subnets and no route to the internet. The RDS
instance is reachable only from inside the VPC. Reaching it from outside needs a deliberate change to the Blueprint
that passes the policy checks. The pilot does not need it.
