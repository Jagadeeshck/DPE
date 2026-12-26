# API reference

Control plane REST API v1, contract version 1.14.0. Generated from [`docs/contracts/rest-api-v1.yaml`](../contracts/rest-api-v1.yaml). Do not edit by hand: run `python scripts/docs_tools.py build-api`.

- Full reference with schemas: [index.html](index.html) (static page, open it in a browser).
- Every route is tenant-scoped. The tenant comes from the credential only. Another tenant's resource returns 404. A suspended tenant gets 403 on every non-GET method.

## access-requests

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/access-grants` |  |
| POST | `/v1/access-grants/{id}/review` | Complete the access review of a grant in `review_due` (approver or admin) |
| GET | `/v1/access-notices` | Notices addressed to the caller (for example a rejected access request). Other users' notices are never returned. |
| POST | `/v1/access-notices/{id}/read` | Mark one of the caller's notices as read. Another user's or tenant's id is 404. |
| GET | `/v1/access-requests` |  |
| POST | `/v1/access-requests` |  |
| GET | `/v1/access-requests/{id}` |  |
| POST | `/v1/access-requests/{id}/approve` |  |
| POST | `/v1/access-requests/{id}/reject` |  |
| POST | `/v1/access-requests/{id}/revoke` | Request revocation of an active grant (requester, approver or admin) |

## accounts

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/accounts` |  |
| POST | `/v1/accounts` | Register a customer-supplied Tenant_Account |
| POST | `/v1/accounts/{id}/verify` |  |
| PUT | `/v1/environments/{id}/account` | Bind a registered Tenant_Account to an environment (admin only) |
| GET | `/v1/environments/{id}/state-backend` | Read the state backend bound to an environment |
| PUT | `/v1/environments/{id}/state-backend` | Bind a state backend to an environment |
| POST | `/v1/environments/{id}/state-backend/replace` | Replace the state backend of an environment (admin only, audited) |
| POST | `/v1/state-backends/{id}/verify` |  |

## agents

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/agents/workflow` | Run the agent workflow. Agents can read, generate and validate only. |
| POST | `/v1/agents/{type}` |  |

## audit

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/audit/events` |  |

## auth

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/auth/discover` | Login options for an email or tenant slug. Same shape for unknown domains; no secrets. |
| GET | `/v1/auth/jwks` | Public keys of the DPE token issuer. |
| POST | `/v1/auth/login` | Native login. The tenant is found from the user name or `tenant`; a `tenant_id` field is ignored. Every credential failure is the same 401. |
| POST | `/v1/auth/logout` |  |
| POST | `/v1/auth/mfa/disable` | Remove the caller's own TOTP after one valid code or recovery code. Refused when the Tenant policy requires MFA for the role. |
| POST | `/v1/auth/mfa/enroll` | Start TOTP enrolment with an `mfa_token` from login or a signed-in session. The secret is shown once. |
| GET | `/v1/auth/mfa/status` | The caller's own MFA state (profile page). |
| POST | `/v1/auth/mfa/verify` | Complete login with a TOTP code or recovery code, or confirm enrolment (returns recovery codes once). |
| POST | `/v1/auth/password/change` | Change the caller's own password. Revokes the user's sessions. |
| POST | `/v1/auth/platform/login` | Operator login on the platform realm chain. The token is accepted only on platform routes. |
| GET | `/v1/auth/platform/realms` | Platform operator only (platform token). |
| POST | `/v1/auth/platform/realms` | Platform operator only (platform token). |
| GET | `/v1/auth/platform/users` | Platform operator only (platform token). The operator accounts of the platform chain. |
| PUT | `/v1/auth/platform/users/{user_id}` | Platform operator only (platform token). Disable, enable or reset the password of an operator account. |
| POST | `/v1/auth/platform/users/{user_id}/unlock` | Platform operator only (platform token). |
| GET | `/v1/auth/realms` | Admin only. Realms of the tenant in chain order. |
| POST | `/v1/auth/realms` | Admin only. Config holds references to secrets, never raw secrets. A bound (issuer, audience) returns a generic 409. |
| PUT | `/v1/auth/realms/order` | Admin only. Sets the chain order from a list of realm ids. |
| DELETE | `/v1/auth/realms/{id}` | Admin only. |
| PUT | `/v1/auth/realms/{id}` | Admin only. |
| POST | `/v1/auth/realms/{id}/test` | Admin only. Fetches discovery and keys (https, public hosts only, no redirects) and validates a sample token when given. |
| POST | `/v1/auth/refresh` | Rotate a refresh token. Presenting a rotated token again revokes the whole token family. |
| GET | `/v1/auth/role-mappings` | Admin only. |
| POST | `/v1/auth/role-mappings` | Admin only. The highest role among matching mappings wins; no match gives no access. |
| POST | `/v1/auth/role-mappings/preview` | Admin only. The roles a sample identity would receive. |
| DELETE | `/v1/auth/role-mappings/{id}` | Admin only. |
| PUT | `/v1/auth/role-mappings/{id}` | Admin only. |
| GET | `/v1/auth/users` | Admin only. Local accounts of the tenant; never a hash, secret or recovery code. |
| POST | `/v1/auth/users` | Admin only. Without `password`, a one-time password is returned once and must be changed at first login. |
| DELETE | `/v1/auth/users/{id}` | Admin only. Disables the account and revokes its sessions. |
| PUT | `/v1/auth/users/{id}` | Admin only. Status, role, or `reset_password` (returns a one-time password once). |
| POST | `/v1/auth/users/{id}/lock` | Admin only. Locks the account until an administrator unlocks it; its sessions end. |
| POST | `/v1/auth/users/{id}/unlock` | Admin only. |

## blueprints

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/blueprints` | Save a new Blueprint version (rows are never updated) |
| POST | `/v1/blueprints/validate` |  |
| GET | `/v1/blueprints/{id}/versions` |  |

## change-requests

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/change-requests` |  |
| GET | `/v1/change-requests/{id}` |  |
| POST | `/v1/change-requests/{id}/break-glass` | Emergency change (admin approval and reason required) |
| GET | `/v1/change-requests/{id}/evidence` |  |
| GET | `/v1/change-requests/{id}/package` |  |
| POST | `/v1/change-requests/{id}/package` |  |
| POST | `/v1/change-requests/{id}/ticket` | Create the ServiceNow change ticket or attach an imported reference |

## connections

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/connections` |  |
| POST | `/v1/connections` |  |
| GET | `/v1/connections/{id}` |  |
| POST | `/v1/connections/{id}/verify` |  |

## connectors

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/connector-plugins` | Verify and record a signed connector plugin (admin only) |
| GET | `/v1/connectors` |  |
| PUT | `/v1/integrations/connectors/{platform}` | Set the connector admin credential reference (admin only) |

## delivery

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/delivery/dora` |  |
| GET | `/v1/delivery/runs` |  |
| GET | `/v1/security/findings` |  |
| POST | `/v1/security/findings/import` | Import SARIF, CycloneDX, SPDX, Trivy JSON or gitleaks JSON |

## deployments

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/deployments/apply` |  |
| POST | `/v1/deployments/destroy` |  |
| POST | `/v1/deployments/plan` |  |
| GET | `/v1/deployments/{id}` |  |
| POST | `/v1/deployments/{id}/approve` |  |
| POST | `/v1/deployments/{id}/cancel` |  |
| GET | `/v1/deployments/{id}/logs` |  |
| POST | `/v1/deployments/{id}/reject` |  |

## environments

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/environments` |  |
| POST | `/v1/environments` |  |
| DELETE | `/v1/environments/{id}` |  |
| GET | `/v1/environments/{id}` |  |
| PUT | `/v1/environments/{id}` |  |

## governance

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/freezes` |  |
| GET | `/v1/governance/profiles/{environment_id}` |  |
| PUT | `/v1/governance/profiles/{environment_id}` |  |
| GET | `/v1/projects/{id}/promotion-path` |  |
| PUT | `/v1/projects/{id}/promotion-path` |  |

## incidents

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/environments/{id}/day2-changes` | Day-2 operation as a normal change. `scale`, `config_change` and `upgrade` create Blueprint version N+1 and a plan run. `destroy` plans the latest Blueprint with `outputs.day2_operation = destroy` and creates no version. |
| GET | `/v1/incidents` |  |
| GET | `/v1/incidents/{id}` | Incident with its stored remediation proposals. |
| POST | `/v1/incidents/{id}/analyze` | Analyze with evidence read through the gateway. A degraded gateway yields no causes, never invented ones. |
| POST | `/v1/incidents/{id}/evaluate-clearance` | Record clearance after the observation window (tenant setting `incident_observation_window_seconds`, default 900) when the observation source reports healthy. Unknown evidence never changes state. Conflict code `no_completed_remediation`. |
| GET | `/v1/incidents/{id}/remediations` |  |
| POST | `/v1/incidents/{id}/remediations` | Propose remediation actions as Blueprint diffs and store them. Nothing is applied. Idempotent per action and blueprint version. |
| POST | `/v1/incidents/{id}/remediations/{remediation_id}/select` | Create Blueprint version N+1 from the stored diff and a plan run linked to the incident. Nothing is applied. Policy, approval and apply follow the deployment routes. Conflict codes `remediation_stale`, `remediation_already_selected`, `account_mismatch`. |
| GET | `/v1/notification-channels` |  |
| POST | `/v1/notification-channels` | Admin only. The channel holds a SecretRef scoped to the tenant; a plaintext secret-like config key is rejected. |
| DELETE | `/v1/notification-channels/{id}` |  |

## integrations

| Method | Path | Summary |
|---|---|---|
| PUT | `/v1/integrations/dataobs` | Admin only. Create or replace the webhook registration. The HMAC key is a SecretRef scoped to the tenant. |
| PUT | `/v1/integrations/servicenow` |  |

## me

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/me` | Current tenant context and permission matrix for the caller |

## observability

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/observability/health` |  |
| GET | `/v1/observability/lineage` |  |
| GET | `/v1/observability/logs` |  |
| GET | `/v1/observability/metrics` |  |
| GET | `/v1/observability/quality` |  |
| GET | `/v1/observability/resources` |  |
| GET | `/v1/observability/status` | Observability backend, Elasticsearch version and available capabilities |
| GET | `/v1/observability/streams` |  |
| GET | `/v1/observability/traces` |  |

## policies

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/policies` |  |
| PUT | `/v1/policies` |  |
| POST | `/v1/policies/evaluate` |  |

## projects

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/projects` |  |
| POST | `/v1/projects` |  |
| DELETE | `/v1/projects/{id}` |  |
| GET | `/v1/projects/{id}` |  |
| PUT | `/v1/projects/{id}` |  |
| GET | `/v1/workspaces` |  |
| POST | `/v1/workspaces` |  |
| DELETE | `/v1/workspaces/{id}` |  |
| GET | `/v1/workspaces/{id}` |  |
| PUT | `/v1/workspaces/{id}` |  |

## providers

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/providers` | Registry listing with capabilities |

## sre

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/alert-rules` |  |
| PUT | `/v1/alert-rules` |  |
| GET | `/v1/alerts/zero-metrics` |  |
| GET | `/v1/anomaly-jobs` |  |
| PUT | `/v1/anomaly-jobs` |  |
| GET | `/v1/nightshift/handovers` |  |
| PUT | `/v1/oncall/schedules` |  |
| GET | `/v1/slos` |  |
| PUT | `/v1/slos` |  |
| POST | `/v1/standing-approvals` |  |

## tenants

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/tenants` | Create a tenant (platform admin only) |
| POST | `/v1/tenants/{id}/suspend` | Suspend a tenant (platform admin only) |

## usage

| Method | Path | Summary |
|---|---|---|
| PUT | `/v1/quotas` | Set a quota of the calling tenant (admin) |
| GET | `/v1/usage` |  |

## webhooks

| Method | Path | Summary |
|---|---|---|
| POST | `/v1/hooks/dataobs/incidents` | Signed DataObs incident intake. The tenant is resolved from the registration, never from the body. `X-DPE-Registration` is the registration id; `X-DPE-Signature` is `sha256=<hex>` (HMAC-SHA256 over the raw body with the key behind the registration's SecretRef). Unknown registration, unresolvable secret and bad signature give the same 401; a bad signature for a known registration also appends the tenant audit event `security.webhook_signature_invalid`. A body `tenant_id` that differs from the registration's tenant gives 403. A body over 256 KiB gives 413. A repeated `incident_id` returns the existing incident. |
| POST | `/v1/hooks/delivery/{source}` | Signed delivery webhook (GitHub Actions, GitLab CI, Jenkins, Azure DevOps) |
| POST | `/v1/hooks/kibana/alerts` | Kibana alert signal (Elasticsearch observability backend). The tenant is resolved from `X-DPE-Registration` (a DataObs registration id). `X-DPE-Token` must equal the secret behind that registration's SecretRef (constant-time compare). Unknown registration, unresolvable secret and wrong token give the same 401; a wrong token for a known registration also appends `security.webhook_signature_invalid` (once per 5-minute window). Only `rule_id` is read from the body, and it must carry the tenant prefix (422 otherwise). DPE then pulls the rule's alerts from Elasticsearch and creates one incident per active alert (`source_ref` `kibana:<alert uuid>`); recovered alerts are marked on their incident. A suspended tenant gets 403, more than 120 valid signals per registration and window give 429, and a body over 256 KiB gives 413. |

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
