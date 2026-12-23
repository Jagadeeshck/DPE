# AWS pilot: prerequisites and known issues

## Prerequisites

- PostgreSQL reachable from the API and the worker. Set `DPE_DATABASE_URL` on both to enable queue mode.
- The secrets reader role described in [aws-secrets-reader.md](aws-secrets-reader.md), and
  `DPE_AWS_SECRETS_READER_ROLE_ARN` on the worker.
- In each tenant's AWS account: a deployer role whose trust policy names the worker's identity and requires the
  ExternalId. The ExternalId is stored as a secret named `dpe/tenants/<tenant_id>/<name>`.
- The registered account id of the tenant account equals the account in the role ARN. A different account is refused
  with `account_mismatch` before any STS call.
- boto3 is installed in the worker image.

## Packaging notes

- The worker stops between jobs on SIGTERM. The termination grace period (Kubernetes
  `terminationGracePeriodSeconds`, systemd `TimeoutStopSec`) must exceed the longest expected apply. A hard kill
  leaves Terraform's lock item in DynamoDB.

## Known issues

- Governed applies (runs tied to a change request) are not finalised in queue mode: the change request is not closed
  and no evidence bundle is attached when the worker finishes. Use an environment without a change request for the
  pilot.
- A state backend's configuration cannot be changed once set (a PUT with different config returns 409). To correct a
  typo in the bucket or lock table name, a platform operator deletes the environment's `state_backends` row in
  PostgreSQL (there is no API route for it yet) and the tenant sends the PUT again. Re-verify (`POST .../verify`) only helps when the AWS side was fixed.
- The worker reuses the assumed-role credentials of an account for 120 seconds during state-backend checks. Those
  AssumeRole calls carry the session name `dpe-verify-<tenant>` without a run id.
