# Rollback and teardown runbook

You run every command that changes the AWS account. Agents never apply or destroy.

## Principles

- A failed run does not roll back by itself. Terraform leaves what it created. State is the source of truth.
- A run in `needs_review` means a failure happened after Terraform started changing things. DPE does not retry it.
  A human decides the next step.
- Do not edit or delete the state object by hand unless step "Recover state" below says so.

## A. Plan failed

No cloud change was made. Read `GET /v1/deployments/<ID>/logs`, fix the cause (Blueprint, policy, permissions,
credentials expired, backend unreachable) and plan again. Typical codes: `state_backend_unavailable`,
`account_mismatch`, `secret_unavailable`.

## B. Apply failed or ended `needs_review`

1. Stop. Do not start a second apply.
2. Read the run logs and the Terraform error. Check the state backend lock: a stale lock appears in the DynamoDB table
   `dpe-terraform-locks`. Only remove a lock after you confirm no run is active for that environment
   (the console run list), then release it from the console or with
   `terraform force-unlock <LOCK_ID>` run by you in the worker's workdir.
3. Choose one:
   - **Fix forward (preferred).** Fix the cause (usually a missing permission or a quota), create a new plan, review it
     (it should show only the remaining resources), approve and apply.
   - **Roll back.** Create a destroy plan, get a `destroy` approval and run destroy (section D). This removes
     everything Terraform already created.
4. If the account has resources that are not in state (an apply was cut off mid-create), import or delete them by
   hand, then plan again. A plan that shows an unexpected create for an existing name means this case.

## C. Roll back to an earlier Blueprint version

Blueprint versions are immutable. To go back, create a new version with the old content (`POST
/v1/blueprints`), then plan, review, approve and apply as usual. The plan shows what will be changed or removed.

## D. Teardown (destroy)

1. Confirm the environment is the pilot one and the account is the sandbox account.
2. Back up anything you need: snapshot the RDS instance (the module also takes a final snapshot) and copy objects out
   of the Blueprint bucket. Versioned buckets with objects must be emptied first, or the destroy fails with
   `BucketNotEmpty`.
3. Refresh the credentials secret.
4. Plan, review that every resource listed is in the pilot environment, approve with type `destroy`, run destroy
   (see [guide.md](guide.md), step 12).
5. Verify in AWS that the VPC, subnets, security group, DB subnet group, RDS instance and bucket are gone.

## E. Cleanup of leftovers

| Item | Why it remains | Action |
|---|---|---|
| RDS final snapshot `<name>-final` | The module takes it on delete | Delete in the RDS console when not needed |
| RDS managed master secret | Deleted by AWS with a recovery window | Wait, or force delete if allowed |
| State objects under `tenants/<TENANT_ID>/projects/<PROJECT_ID>/envs/<ENVIRONMENT_ID>` | Versioned bucket keeps history | Delete all versions after you no longer need them |
| State bucket and `dpe-terraform-locks` table | Created by the bootstrap, not by DPE | Remove with `terraform destroy` in the bootstrap directory, run by you, after emptying the bucket |
| IAM role `dpe-pilot-deployer` and its policy | Created by you | Delete when the pilot ends |
| Credentials secret | Created by you | Delete or let it expire |
| Kibana space and tenant indices | Created in Elasticsearch | Remove when the pilot tenant is retired |

Final check: Cost Explorer shows no new charges for the sandbox account the next day, and the account has no resources
tagged `dpe_tenant=<TENANT_ID>` (Resource Groups Tagging API or the console tag editor).

## F. Recover state

Bucket versioning keeps earlier state versions. If state is corrupted, list versions of
`tenants/<TENANT_ID>/projects/<PROJECT_ID>/envs/<ENVIRONMENT_ID>` and restore the last good one with `aws s3api
copy-object`. Run a plan and confirm it shows no unexpected changes before any apply.
