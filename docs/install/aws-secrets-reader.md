# AWS secrets reader role (platform account)

The worker reads cloud secrets (the STS ExternalId of a tenant's role, or a `json_env` credential) from AWS Secrets
Manager. It must never be able to read another tenant's secret, even if a name check is bypassed. Two layers apply.

1. **Names.** A reference with backend `aws-secretsmanager` must name a secret under `dpe/tenants/<tenant_id>/`.
   The API answers 422 `secret_name_not_in_tenant_namespace` otherwise. The resolver and the backend refuse the same
   names before any AWS call. Full ARNs, `..` and another tenant's prefix are refused.
2. **IAM.** For every read the worker assumes the secrets-reader role with the session tag `dpe_tenant=<tenant_id>`.
   The role's policy allows `secretsmanager:GetSecretValue` only on
   `arn:aws:secretsmanager:*:*:secret:dpe/tenants/${aws:PrincipalTag/dpe_tenant}/*`.

## Set up

1. Create the role `dpe-secrets-reader` in the platform account.
2. Attach `examples/aws/secrets-reader-policy.json` as its permissions policy.
3. Use `examples/aws/secrets-reader-trust-policy.json` as its trust policy. Replace the placeholders with the worker's
   own role. `sts:TagSession` is required, because the tenant tag is passed as a session tag.
4. Set `DPE_AWS_SECRETS_READER_ROLE_ARN` on the worker to the role's ARN. Without it the worker refuses to resolve
   cloud secrets, except in local development mode (`DPE_DEV_MODE=true`), where it uses its own credentials.
5. Create each tenant's secrets with names starting `dpe/tenants/<tenant_id>/`. Keep the worker's own role free of
   `secretsmanager:*` permissions.
