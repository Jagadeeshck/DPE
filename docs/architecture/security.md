# Security architecture

This page explains where each security control sits in the architecture. The control list, with the exact wording of
each rule, is [docs/security-model.md](../security-model.md); this page links to it instead of repeating it. The
normative sources are the contracts: [tenancy](../contracts/tenancy.md), [governance](../contracts/governance.md),
[state backend](../contracts/state-backend.md) and [repository](../contracts/repository.md). For tenant isolation see
[tenancy.md](tenancy.md).

## Authentication realms

Each tenant has an ordered chain of realms, and the platform has its own chain for operators. Sign-in first identifies
the tenant (`GET /v1/auth/discover`, by email domain or slug). Only that tenant's realms then run. Bearer tokens are
routed by (issuer, audience).

| Realm | Credential | Notes |
|---|---|---|
| `native` | Local account, password and TOTP | argon2id hashes, 12 character minimum, TOTP optional for tenant users (required for roles in the tenant setting `mfa_policy.required_roles`, always for operators), recovery codes stored as hashes. Tenant setting `native_login` is `enabled`, `break_glass_only` or `disabled` |
| `oidc` | Customer identity provider, access token | Discovery with SSRF checks. The access token is the bearer and `aud` must match the realm. ID tokens are rejected |
| `jwt` | Service account JWT | JWKS URL or pinned public keys, `sub` pattern, maximum token lifetime |
| API token | Static token, stored hashed | Stays in the chain unchanged |

Rules of the chain:

- A realm that recognises a credential and rejects it ends the chain (fail closed). A credential no realm recognises
  gets the generic 401.
- Role mapping rules (`/v1/auth/role-mappings`) turn identity facts into a role. The highest matching role wins, and no
  match means no access. A rule on an identity field must be anchored to a realm, so an external token cannot copy a
  local admin's name and inherit that admin's role.
- Native login issues DPE-signed RS256 access tokens (15 minutes by default, `DPE_AUTH_ACCESS_TTL_SECONDS`) and rotating
  refresh tokens with reuse detection (`DPE_AUTH_REFRESH_TTL_SECONDS`). The signing key sits behind a secret reference
  (`DPE_AUTH_SIGNING_KEY_REF`), carries a `kid`, rotates with an overlap (`DPE_AUTH_KEY_OVERLAP_SECONDS`) and is published
  at `GET /v1/auth/jwks`.
- First start with `DPE_AUTH_ISSUER` set runs a bootstrap that creates the first tenant admin and a platform admin with
  one-time passwords that expire after 24 hours. They are written to a secret reference or a new 0600 file
  (`DPE_BOOTSTRAP_ADMIN_SECRET_REF`, `DPE_BOOTSTRAP_PLATFORM_SECRET_REF`, `DPE_BOOTSTRAP_DIR`), never printed or logged.
- Failed sign-ins slow down instead of locking the account. After 5 failures from one address for one account, the next
  attempt from that address waits 2^(n-5) seconds, up to 15 minutes. After 10 failures for an account from any address,
  every attempt waits 2^(n-10) seconds, up to 30 seconds, so a stranger can delay the owner by 30 seconds at most. Counters
  are forgotten after 15 quiet minutes. Every failure for a known tenant is audited. Behind a reverse proxy, set
  `DPE_TRUSTED_PROXIES` so the limiter sees the client address (the header is read only from those peers).
- MFA is checked on every request and on every refresh for users who enrolled, roles in `mfa_policy.required_roles` and operators. A session that has
  not passed the second factor gets 401 `mfa_required` and can only complete the MFA step.
- Sessions are revoked when the user's role changes (including through a realm role rule), when the user is disabled,
  locked, deleted or has a password change, and when a native realm is disabled, deleted or reconfigured. A revoked
  session is refused at once, within the live-session cache (`DPE_AUTH_SESSION_CACHE_SECONDS`, 30 seconds at most).
- Outbound IdP fetches (discovery, JWKS) have one total deadline (`DPE_AUTH_FETCH_DEADLINE_SECONDS`, default 10 seconds).
  A failed fetch is remembered for 15 seconds.
- The bootstrap is atomic: the tenant, the admins and the realm are created together or not at all, so a failed first start
  can be retried.
- Host recovery without HTTP: `python -m dpe_api.auth_cli` (`reset-password`, `reset-mfa`, `retire-key`).

Decision record: [ADR 0004](decisions/0004-authentication-realms.md).

## Roles

Four roles, one static permission matrix (see the tenancy contract):

| Permission | viewer | builder | approver | admin |
|---|---|---|---|---|
| read | yes | yes | yes | yes |
| write (blueprints, plan, access requests, incident analysis) | no | yes | yes | yes |
| approve (apply, destroy, access requests, standing approvals) | no | no | yes | yes |
| admin (users, connections, accounts, policies, governance profiles, integrations, break-glass) | no | no | no | yes |

With separation of duties on, the approver must differ from the requester. The console hides what a role cannot use;
the API enforces every permission.

## Secrets are references

- DPE stores and passes `SecretRef` values (backend, name, tenant scope) and never a raw secret. Input that puts a
  secret value in connection metadata is refused with `PLAINTEXT_SECRET`.
- Backends: `aws-secretsmanager` (names must be under `dpe/tenants/<tenant_id>/`, read through the
  `DPE_AWS_SECRETS_READER_ROLE_ARN` role with a `dpe_tenant` session tag, see
  [../install/aws-secrets-reader.md](../install/aws-secrets-reader.md)), `platform-file` for installs without a cloud
  secret manager ([ADR 0008](decisions/0008-platform-file-secret-backend.md)), `local-file` for the signing key and TOTP
  seeds that DPE writes itself on those installs (0600 files under `DPE_AUTH_SECRETS_DIR`, names under
  `dpe/tenants/<owner>/auth/`), and `env`, which works only with
  `DPE_DEV_MODE=true`.
- A reference is resolved only inside the job that needs it, with that job's tenant context. The resolver refuses a
  reference scoped to another tenant.
- `SecretValue` prints nothing in `repr` or `str`. The `Redactor` in `dpe.secrets` runs over logs, API errors, agent
  inputs and outputs, and gateway query text. Each job and each tenant has its own redaction state.
- Sensitive Terraform outputs are redacted in API responses. Validation errors drop the submitted input, because it
  could hold a raw secret.

## Audit chain

Every mutation appends one audit event in the same transaction: actor, action, resource, tenant, timestamp. The events
of one tenant form a hash chain: the hash of an event is SHA-256 over the previous hash and the canonical event fields,
and the first event links to a genesis value of 64 zeros (`dpe_store/audit_chain.py`). The repository has no update or
delete for audit, and PostgreSQL triggers reject UPDATE, DELETE and TRUNCATE. Reads are tenant-filtered
(`GET /v1/audit/events`). Verification steps are in [../operations/runbooks.md](../operations/runbooks.md). Metadata
never holds a secret value, a `SecretRef`, a comment body or statement text.

## Plan, approve, apply

```mermaid
flowchart LR
    plan["plan<br/>run queued, no cloud change"] --> pol["policy check<br/>blocking failure stops approval"]
    pol --> appr["approval<br/>approver or admin"]
    appr --> gate{"can_apply<br/>approved, same plan, same Blueprint version,<br/>governance gate open"}
    gate -->|yes| apply["apply run queued"]
    gate -->|no| block["409 with reason"]
```

`can_apply` (`dpe_api/governance/apply_guard.py`) is the single function that decides. Apply is accepted only with an
approved Approval of type `apply` that references the plan run, with the same Blueprint version. Destroy needs its own
approval of type `destroy`. Production needs at least one approval. The governance gate adds N distinct approvers, an
open change window, no freeze and a valid ServiceNow ticket where the profile asks for them. Terminal runs are
immutable. Before Terraform starts, the worker also checks that the state backend is `active` and that the credential's
account equals the registered account.

## Agents never apply

Agents hold `read`, `generate` and `validate` only. `AgentRegistry` refuses an agent that declares anything else.
Agents cannot approve, apply or destroy, and every agent call is audited with actor type `agent`. The access request
decision refuses an agent actor. Night_Shift runbooks run through the normal worker path under an unexpired
Standing_Approval, never through an agent. Drift detection uses a refresh-only plan and has no apply path.

## Network defaults

- Cloud components are private by default: no internet gateway in the example network, blocked public storage access,
  databases not publicly accessible, encryption at rest. A public flag must be set deliberately and policies evaluate
  it.
- Terraform state and its lock live in the tenant's own account by default.
- A job uses one role in one account. A run whose account differs from the one bound to the environment ends before
  Terraform changes anything.
- Put TLS in front of the console and API and keep the PostgreSQL port closed. The Helm chart ships default-deny
  NetworkPolicies and pods that meet the `restricted` Pod Security Standard. VM units run with `NoNewPrivileges` and
  `ProtectSystem=strict`.
- ServiceNow calls go only to `*.service-now.com` plus hosts listed in `DPE_SERVICENOW_ALLOWED_HOSTS`, and private
  addresses are refused.

## Webhooks

| Endpoint | Authentication |
|---|---|
| `POST /v1/hooks/dataobs/incidents` | HMAC-SHA256 over the raw body, header `X-DPE-Signature: sha256=<hex>`, with a per-tenant secret reference. `X-DPE-Registration` finds the tenant |
| `POST /v1/hooks/delivery/{source}` | The same HMAC scheme. Bodies over 1 MB are refused before the HMAC is computed. The ingestion code is in `dpe_obs/delivery`. `X-DPE-Registration` finds the tenant and its secret reference |
| `POST /v1/hooks/kibana/alerts` | Accepted exception: Kibana connectors cannot sign a request, so a per-tenant static token (`X-DPE-Registration` plus `X-DPE-Token`) is compared in constant time over TLS. The payload is not trusted. See [ADR 0007](decisions/0007-kibana-signal-then-pull.md) |

An invalid signature returns 401 and writes a security audit event. Those events are rate limited per registration so
an attacker cannot flood the audit chain.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
