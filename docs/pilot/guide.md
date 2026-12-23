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
   **Important:** in this build the API and worker create their secret resolver with no cloud backend
   (`SecretResolver({})`). An `aws-secretsmanager` reference is accepted but only resolves if your deployment injects
   a backend for it. The only backend built in is `env`, which works only when `DPE_DEV_MODE=true`. See
   [prerequisites.md](prerequisites.md) and the known issues in the release notes. Settle this with the build owner
   before the sandbox run.
3. Verify the connection **before** registering the account. The account call returns `409 connection_not_active`
   until the connection status is `active`:
   ```bash
   api -X POST $DPE_URL/v1/connections/<CONNECTION_ID>/verify
   ```
   This check is local. It confirms the reference scope matches your tenant and that the secret backend is available.
   It makes no call to AWS and does not compare the account id. Status `active` means those two checks passed, not
   that the credentials work. DPE never compares the registered account id with the account the credentials resolve to,
   at verify, plan or apply. Terraform runs in whichever account the credentials belong to.
4. Register the account (the sandbox account id, as a string) and bind the connection:
   ```bash
   api -X POST $DPE_URL/v1/accounts -d '{"provider_id":"aws","external_id":"<AWS_ACCOUNT_ID>","connection_id":"<CONNECTION_ID>"}'
   api -X POST $DPE_URL/v1/accounts/<ACCOUNT_ID>/verify
   ```
5. Bind the account to the environment in the console (environment settings).
6. **Mandatory manual check before the first plan.** Assume the DPE role yourself with the same credentials DPE will use
   and run `aws sts get-caller-identity`. Confirm the `Account` value equals `<AWS_ACCOUNT_ID>` and is the sandbox
   account. Do not plan if it differs.
## 4. Bootstrap state
Follow [state-bootstrap.md](state-bootstrap.md) if you have not yet.
**Gap in this build:** binding a state backend to an environment (`PUT /v1/environments/{id}/state-backend`) and
verifying it (`POST /v1/state-backends/{id}/verify`) are defined in `docs/contracts/rest-api-v1.yaml` but are **not
implemented** in `src/dpe_api`. Only the repository layer and the `dpe_state` library have state-backend records.
Without an `active` backend a run fails preflight with `state_backend_unavailable`. Do not try the calls above. Ask the
build owner to add the routes, or to bind the backend record through the repository, before step 7. This is a release
blocker for the AWS apply checks in the validation checklist until resolved.
## 5. Verify
```bash
api -X POST $DPE_URL/v1/connections/<CONNECTION_ID>/verify
api -X POST $DPE_URL/v1/accounts/<ACCOUNT_ID>/verify
```
Expected: status `active` for each (scope and backend availability only, see step 3). State backend verification
(access, lock and encryption) has no REST route in this build. Check the bucket and lock table with the AWS CLI
instead, as listed in [state-bootstrap.md](state-bootstrap.md).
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

Refresh the credentials secret first if its session is older than about 45 minutes.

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

Refresh credentials again if needed. The apply is accepted only if an approved `apply` approval references that plan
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
- API: `GET /v1/observability/status` should show `backend: elasticsearch`, your cluster version and `status: ok`.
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
