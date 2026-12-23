# State bootstrap in the tenant account

DPE's default state strategy is `tenant_account`: Terraform state and its lock live in the customer's own account.
The module `terraform/aws/modules/state_bootstrap` creates them once per tenant account:

- An S3 bucket with versioning, AES256 encryption and all public access blocked.
- A DynamoDB table `dpe-terraform-locks` (key `LockID`, pay per request, encrypted).
- Tags `dpe_tenant`, `dpe_project` and `dpe_environment` on both.

State keys inside the bucket are `tenants/{tenant}/projects/{project}/envs/{environment}`, so one bucket serves every
environment of the tenant without collisions.

You run this step with your own administrator access in the sandbox account. DPE does not run it.

## Steps

1. Pick ids. Use the tenant, project and environment ids from the console (canonical lowercase UUIDs). Create the
   project and environment first if they do not exist yet (see [guide.md](guide.md), step 2).
2. Copy and edit the variables:

   ```bash
   cp examples/pilot/aws/bootstrap.tfvars.example /tmp/bootstrap.tfvars
   ```

   Set `bucket_name` to a globally unique name and the three ids.
3. Review the plan, then apply it yourself:

   ```bash
   cd terraform/aws/modules/state_bootstrap
   terraform init
   terraform plan -var-file=/tmp/bootstrap.tfvars
   terraform apply -var-file=/tmp/bootstrap.tfvars
   ```

4. Record the outputs `bucket` and `lock_table`.
5. Keep the bootstrap's own local state file (`terraform.tfstate` in that directory) somewhere safe. It is the only
   record of these two resources. Do not delete the bucket while any environment still has state in it.
6. Fill the placeholders in the IAM permissions policy with the bucket name (see [prerequisites.md](prerequisites.md))
   and re-apply the policy.
7. Binding the backend to the environment and verifying it from DPE has no REST route in this build (see guide
   step 4). Until the owner provides a way, confirm by hand: `aws s3api get-bucket-encryption` and
   `aws s3api get-public-access-block` on the bucket, and `aws dynamodb describe-table` on the lock table.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `BucketAlreadyExists` | The bucket name is taken globally. Choose another. |
| Manual check of access failed | The role policy does not allow the bucket or the `tenants/<TENANT_ID>/*` prefix |
| Manual check of the lock table failed | The DynamoDB table name or region in the config differs from the table created |
| Run fails with `state_backend_unavailable` | The backend is not `active`, or the bucket is unreachable. Fix and re-bind |
