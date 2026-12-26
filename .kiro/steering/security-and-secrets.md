---
inclusion: always
---

# Security, secrets and deployment safety

## Secrets

- Store and pass **references only** (`SecretRef` with provider, name and tenant scope). Never store, log, return, audit or put a raw secret value in an agent input or output, test fixture, Terraform file, example config or commit.
- Cloud_Connections hold a Secret_Reference plus non-secret metadata. Prefer role assumption or federated credentials (AWS, GCP, Azure).
- `value_from_env` references are allowed only in local development mode.
- Resolve a reference only inside the job that needs it, with that job's TenantContext. The resolver refuses a reference whose scope differs from the tenant.
- `SecretValue` must not print its value in `repr` or `str`. Run a `Redactor` over logs, outputs and error messages. Failure messages for unresolved references must not include the value.
- Sensitive Terraform outputs are redacted in API responses.
- Use `.env.example` and `config/config.example.yaml` for placeholders. Gitleaks runs in pre-commit and CI (`.gitleaks.toml`).

## Plan, approve, apply

1. `plan` creates a Deployment_Run of action plan and queues it for a worker.
2. Policies are evaluated on the Blueprint and plan. A blocking failure prevents approval and returns the rule id and a remediation message.
3. An approver (role approver or admin) approves. Separation of duties, when enabled, rejects the requester as approver. Production environments need at least one approval, and governance may require N distinct approvers, an open change window, no freeze and a valid ticket.
4. `apply` is accepted only when an approved Approval of matching type (`apply` or `destroy`) references that plan run and the Blueprint version equals the planned version. All of this lives in one function, `can_apply`.
5. Destroy needs its own Approval of type destroy.

**Agents never apply.** Agent tool permissions are read, generate and validate. Night_Shift runbooks run through the normal worker path under an unexpired Standing_Approval, never through an agent. Drift detection never applies.

## Other rules

- MFA: platform operators always need TOTP. From task 22.15 (pilot), Tenant users (admins included) enrol TOTP optionally from their profile, unless the Tenant `mfa_policy.required_roles` names one of their Roles.
- Authentication: ordered realms per tenant (native local accounts with argon2id and TOTP, customer OIDC, JWT service accounts) plus hashed static API tokens. Unauthenticated access exists only in the explicit local development setting.
- Validate input at API boundaries. Use parameterized queries. No string-built SQL or Elasticsearch queries from user input.
- Cloud networking defaults to private access.
- Webhooks verify an HMAC signature using a per-tenant secret reference. Invalid signature returns 401 and writes a security audit event.
- **Accepted exception (Kibana alert signal):** Kibana connectors cannot sign each request, so `POST /v1/hooks/kibana/alerts` uses a per-tenant static token over TLS, from its own SecretRef (separate from the HMAC registration secret), compared in constant time, throttled and audited. The payload is never trusted: DPE pulls the alerts through the tenant-scoped gateway. All other webhooks keep HMAC signatures.
- Do not run `terraform apply` or `destroy` against real accounts from an agent session.
