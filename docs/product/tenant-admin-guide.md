# Tenant admin guide
For users with the **admin** role. Admin pages are under **Admin** in the console. The API enforces the role, so a hidden
menu entry is not the only protection. Never paste a secret value into any field. Enter a secret reference (backend,
name, tenant scope).

## First sign-in
When the API starts with `DPE_AUTH_ISSUER` set, a bootstrap creates the first tenant admin and a platform admin with
one-time passwords valid for 24 hours. They are written to a secret reference or a new file under `DPE_BOOTSTRAP_DIR`
(`DPE_BOOTSTRAP_ADMIN_SECRET_REF`, `DPE_BOOTSTRAP_PLATFORM_SECRET_REF`), never printed or logged. Sign in, change the
password (`POST /v1/auth/password/change`) . TOTP is optional for tenant users, admins included: each user can set it up or remove it on the Profile page. To require it for a role, set the tenant setting `mfa_policy` to `{"required_roles": ["admin"]}` when you create the tenant (empty by default); users of those roles must then enrol before they get a token and cannot remove it. Platform operators always need TOTP. The bootstrap is atomic: if the first start fails part way, nothing is left half created, and the next start retries.

## Authentication realms
Admin > **Realms**. Each tenant has an ordered chain. Sign-in finds your tenant by email domain or slug
(`GET /v1/auth/discover`), then runs only that tenant's realms.

| Realm | Use it for |
|---|---|
| native | Local accounts with password (argon2id, 12 characters minimum) and TOTP. Good as a break-glass path |
| oidc | Your identity provider. DPE accepts the access token, not the ID token, and its `aud` must match the realm |
| jwt | Service accounts. Set a JWKS URL or pinned keys, a `sub` pattern and a maximum token lifetime |
| API token | Static tokens, stored hashed |

- Create, edit, reorder and delete realms (`/v1/auth/realms`, `/v1/auth/realms/order`). Realm config holds references to
  secrets, never raw secrets.
- **Test** a realm (`POST /v1/auth/realms/{id}/test`) before you rely on it. It fetches discovery and keys over https from
  public hosts only, and can validate a sample token.
- A realm that recognizes a credential and rejects it ends the chain. There is no fall-through to a weaker realm.
- The tenant setting `native_login` is `enabled`, `break_glass_only` or `disabled`. With `break_glass_only`, only users listed
  in the realm's `break_glass_users` can sign in locally.

## Role mappings
Admin > **Role mappings** (`/v1/auth/role-mappings`). A rule turns identity facts (for example an OIDC group) into a role.
The highest matching role wins, and no match means no access. A rule on an identity field must be tied to a realm. Use
**Preview** (`POST /v1/auth/role-mappings/preview`) to see which roles a sample identity would get before saving.
Tenants that used the older per-tenant OIDC settings have them copied into an `oidc-migrated` realm and rules.

## Users
- **Local users** (`/v1/auth/users`): create accounts, change role or status, reset a password, clear the sign-in delay,
  disable. Without a password, a one-time password is shown once and must be changed at first sign-in. Failed sign-ins
  add growing delays (up to 15 minutes per address, 30 seconds per account) and never lock an account. Changing a user's
  role, disabling, locking or deleting the user, or changing a password ends that user's sessions. Disabling, deleting or
  reconfiguring the native realm ends every local session of the tenant. Users who have enrolled TOTP, roles in `mfa_policy.required_roles` and operators must pass TOTP on every
  request and refresh, otherwise the API answers 401 `mfa_required`.
- **Users and roles** shows the users DPE knows. A user from OIDC who has not been provisioned sees the active tenant only
  in the tenant switcher (see [known-limitations.md](known-limitations.md)).
- Host recovery without the web interface: `python -m dpe_api.auth_cli` with `reset-password`, `reset-mfa` or `retire-key`.

## Connections and accounts
Admin > **Connections**. A connection is a secret reference plus metadata. An account is the cloud account you own.
1. Create the connection (`POST /v1/connections`). For AWS, prefer `auth_mode` `aws_assume_role` with the role ARN in
   `metadata.role_arn`. The worker assumes the role per job. The default `json_env` mode needs a JSON credential you
   refresh before each plan, apply and destroy.
2. **Verify** the connection (`POST /v1/connections/{id}/verify`) first. Creating the account before the connection is
   active returns `409 connection_not_active`.
3. Register the account (`POST /v1/accounts`) and verify it (`POST /v1/accounts/{id}/verify`). A run fails with
   `account_mismatch` if the credential's account differs from the registered one.
Pilot prerequisites and the IAM role are in [../pilot/prerequisites.md](../pilot/prerequisites.md).

## State backends
Each environment needs an active state backend before plan, apply or destroy (`409 state_backend_not_active` otherwise).
Bind one with the **State backend** step of the wizard (`PUT /v1/environments/{id}/state-backend`), read it with `GET`,
and verify it (`POST /v1/state-backends/{id}/verify`). Verification runs in the worker, so a worker must be running. The
default is `tenant_account`: a bucket and lock table in your account, created with the bootstrap module in
[../pilot/state-bootstrap.md](../pilot/state-bootstrap.md). Replacing a backend is admin only and audited
(`POST /v1/environments/{id}/state-backend/replace`). In this release only `tenant_account` on AWS can run.

## Policies
Admin > **Policies** (`GET` and `PUT /v1/policies`). Policies are evaluated on every Blueprint and plan. A blocking failure
stops approval and returns the rule id and a remediation message. Rules marked non-overridable also stop break-glass.
Evaluate a Blueprint without running anything with `POST /v1/policies/evaluate`.

## Governance
Governance profiles are set per environment (`/v1/governance/profiles/{environment_id}`) and managed under
**Governance** (approvers and admins). See [approver-guide.md](approver-guide.md) for the fields. The platform floor for
production is one approval. You can require more, never fewer. Turn on separation of duties in tenant settings to
stop requesters approving their own runs. Freezes are created with `POST /v1/freezes`. For ServiceNow, `PUT
/v1/integrations/servicenow` accepts only `*.service-now.com` hosts plus those listed in `DPE_SERVICENOW_ALLOWED_HOSTS`.

## Quotas and usage
Admin > **Usage**. Quotas are per tenant: `projects`, `environments`, `concurrent_runs` and `agent_calls`. Set one with
`PUT /v1/quotas`. Usage is read with `GET /v1/usage`. Exceeding a quota returns 429 (for runs, `concurrent_runs`).

## Notifications and observability hooks
Admin only: notification channels (`/v1/notification-channels`) hold a secret reference, never a secret. The incident
webhook registration (`PUT /v1/integrations/dataobs`) holds the HMAC key reference. The webhook `POST
/v1/hooks/dataobs/incidents` checks the signature and rejects bad ones with 401 and a security audit event. Kibana alerts
arrive at `POST /v1/hooks/kibana/alerts` with a per-tenant token.

## Connectors
Admin > connector plugins: `POST /v1/connector-plugins` verifies a signed plugin. `PUT /v1/integrations/connectors/{platform}`
sets the connector's admin credential reference. Snowflake is Preview.

## Audit
Admin > **Audit** reads `GET /v1/audit/events`: actor, action, resource, time, and a hash chained to the previous event of
your tenant. It is append-only.

## Suspension
A platform operator can suspend a tenant (`POST /v1/tenants/{id}/suspend`). A suspended tenant is read-only: every
non-GET request and every new run is refused with 403.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
