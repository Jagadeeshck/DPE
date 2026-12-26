# Data flows

Sequence diagrams of the main flows as built on `poc`. Every call shown is a route in
[rest-api-v1.yaml](../contracts/rest-api-v1.yaml) unless it is marked as a library call or a worker task. In every
flow the tenant is taken from the credential, and every mutation writes an audit event ([security.md](security.md)).

## Sign-in

Two paths lead to the same result: a bearer token the API maps to a `TenantContext`.

```mermaid
sequenceDiagram
    actor U as User
    participant C as Console
    participant A as API
    participant R as Realm chain
    participant I as Customer IdP
    participant P as PostgreSQL
    U->>C: Open console, enter email or tenant slug
    C->>A: GET /v1/auth/discover
    A-->>C: Tenant realms (native, oidc)
    alt Native realm
        C->>A: POST /v1/auth/login
        A->>P: Load local user, apply progressive delay, verify argon2id hash
        A-->>C: step mfa_required, mfa_enrol, password_change_required or complete
        C->>A: POST /v1/auth/mfa/verify (TOTP or recovery code)
        A->>P: Create session, rotating refresh token
        A-->>C: DPE-signed access token (RS256) and refresh token
        Note over A,P: Every request and refresh re-checks the live session and, for enrolled users and policy roles, the second factor (401 mfa_required). A role, realm, user or key change revokes the session.
    else OIDC realm
        C->>I: Authorization code flow with PKCE (public client)
        I-->>C: Access token
    end
    C->>A: GET /v1/me with bearer token
    A->>R: Authenticate (issuer and audience pick the realm and tenant)
    R->>I: Fetch discovery and JWKS (SSRF-checked, cached) for oidc and jwt realms
    R->>R: Apply role mapping rules, highest match wins
    A-->>C: User, role, tenant status, memberships
    C->>A: POST /v1/auth/refresh when the access token expires
```

A user who belongs to several tenants switches tenant by signing in again at that tenant's issuer.

## Plan

```mermaid
sequenceDiagram
    actor B as Builder
    participant A as API
    participant P as PostgreSQL
    participant W as Worker
    participant S as Secret backend
    participant T as Tenant cloud account
    B->>A: POST /v1/blueprints
    A->>A: Validate against the Provider_Contract
    A->>P: Append Blueprint version
    B->>A: POST /v1/deployments/plan
    A->>A: Quota, suspended-tenant and state backend checks
    A->>P: Create Deployment_Run (plan) and job row
    A-->>B: 202 with run id
    W->>P: Claim job (FOR UPDATE SKIP LOCKED)
    W->>W: Preflight: backend active, account known
    W->>S: Resolve connection SecretRef with the run's TenantContext
    W->>T: STS AssumeRole, check caller account equals registered account
    W->>W: Render Terraform into /work/tenant/project/environment/run
    W->>T: terraform init, validate, plan (state and lock in the tenant account)
    W->>P: Save redacted logs and plan summary, run becomes succeeded
    A->>A: Policy evaluation on Blueprint and plan
    B->>A: GET /v1/deployments/{id}
    A-->>B: Status, plan summary, policy results
```

Nothing changes in the cloud account during a plan.

## Approve

```mermaid
sequenceDiagram
    actor Q as Approver
    participant A as API
    participant P as PostgreSQL
    Q->>A: GET /v1/deployments/{id}
    A-->>Q: Plan, policy results, cost estimate
    alt Blocking policy failure
        Q->>A: POST /v1/deployments/{id}/approve
        A-->>Q: Refused with rule id and remediation message
    else Policies pass
        Q->>A: POST /v1/deployments/{id}/approve
        A->>A: Role is approver or admin, requester differs when separation of duties is on
        A->>P: Append Approval of type apply, append audit event
        A-->>Q: Approved
    end
    Note over Q,A: POST /v1/deployments/{id}/reject records a rejection
```

## Apply

```mermaid
sequenceDiagram
    actor B as Builder or approver
    participant A as API
    participant G as can_apply and governance gate
    participant P as PostgreSQL
    participant W as Worker
    participant T as Tenant cloud account
    B->>A: POST /v1/deployments/apply (plan run id)
    A->>G: Approval of type apply for this plan, same Blueprint version, N approvers, window, freeze, ticket
    alt Not allowed
        G-->>A: Reason
        A-->>B: Refused with a reason code (approval_required, plan_stale, governance_blocked, ticket_invalid or ticket_unverified)
    else Allowed
        A->>P: Create Deployment_Run (apply), enqueue job
        A-->>B: 202
        W->>P: Claim job
        W->>T: AssumeRole, terraform apply of the planned change
        W->>P: Run becomes succeeded or failed, terminal runs are immutable
        W->>P: Register resources and create default alert rules (post-apply)
    end
```

`POST /v1/deployments/destroy` follows the same path with an approval of type `destroy`. `POST /v1/deployments/{id}/cancel`
asks the worker to stop a queued or running job.

## Drift

Drift detection is implemented in `dpe_api/governance/drift.py` and only reads. On `poc` it is not scheduled: no
worker task or API route calls it, so the console's drift page has no endpoint behind it (see
[Known differences](known-differences-from-spec.md)). The designed flow is:

```mermaid
sequenceDiagram
    participant D as DriftService
    participant R as Refresh-only runner
    participant P as PostgreSQL
    participant N as Notifier
    D->>P: Environments whose drift schedule is due (cron expression)
    D->>R: refresh_only_plan(environment)
    R-->>D: Changes found or none
    D->>P: Record a drift finding
    opt Production environment with drift
        D->>P: Open an incident
        D->>N: Notify channels
    end
    Note over D,R: There is no apply or destroy call in this path
```

Remediation of drift goes through a normal plan, approval and apply.

## Incident to remediation

```mermaid
sequenceDiagram
    participant K as Kibana rule
    participant A as API
    participant E as Elasticsearch
    participant P as PostgreSQL
    actor B as Builder
    participant G as Agents
    participant W as Worker
    K->>A: POST /v1/hooks/kibana/alerts (rule id, registration id and token only)
    A->>A: Constant-time token check, tenant from registration, rule id must carry tenant prefix
    A->>E: Pull the rule's alerts through the tenant-scoped alert source
    A->>P: Create incident from what was read (deduplicated by source_ref)
    A->>A: Notify channels
    B->>A: POST /v1/incidents/{id}/analyze
    A->>G: incident_analysis agent (read, generate, validate)
    G->>E: Read evidence through the gateway
    G-->>A: Causes, each linked to evidence
    B->>A: POST /v1/incidents/{id}/remediations
    G-->>A: remediation agent proposes Blueprint diffs
    B->>A: POST /v1/incidents/{id}/remediations/{remediation_id}/select
    A->>P: Mark selected (409 if already selected), Blueprint version N+1, plan run
    Note over B,W: Plan, policy, approval and apply as in the flows above. Agents never apply
    B->>A: POST /v1/incidents/{id}/evaluate-clearance
    A->>E: Observe the window after the completed remediation
    A->>P: Incident becomes cleared only on healthy evidence
```

The scheduled worker also evaluates clearance and runs a catch-up poll (`DPE_ALERT_POLL_SECONDS`) in case a signal was
lost. Incidents can also arrive from the signed `POST /v1/hooks/dataobs/incidents` webhook when DataObs is the backend.
Day-2 changes (`POST /v1/environments/{id}/day2-changes`) create the next Blueprint version and a plan run the same way.

## Night_Shift

The scheduled worker runs Night_Shift every `DPE_NIGHTSHIFT_TICK_SECONDS` when `DPE_NIGHTSHIFT_ENABLED` is true.
Each tenant is handled separately, under a system TenantContext, with its own configuration from the tenant
setting `night_shift` (business hours, days and time zone). A failure is logged by exception type, counted for that
tenant, and does not stop the other tenants.

```mermaid
sequenceDiagram
    participant S as Scheduled worker
    participant P as PostgreSQL
    participant G as Agents
    participant E as Elasticsearch
    participant N as Notification channels
    participant W as Worker
    S->>P: Tenants; settings night_shift (skip when absent or disabled)
    Note over S: Outside the tenant's business hours only
    S->>P: Record shift start (first tick of the shift)
    S->>P: Reserve the open incident (one winner across processes)
    S->>E: Evidence through the tenant-scoped gateway
    S->>G: incident_analysis agent (read and generate only)
    S->>S: Runbook for the cause, resource to environment, profile allows standing approvals
    alt Covering standing approval
        S->>P: Consume one use (conditional UPDATE, one winner)
        S->>P: Run (apply, incident id, runbook marker) and a normal job
        W->>P: Claim the job
        W->>P: Re-check: tenant active, approval spent, unexpired, scope covers the run
        W->>W: Runbook executor (never Terraform, never an agent)
        W->>P: Run succeeded or failed
    else No approval, no runbook, suspended tenant or enqueue failure
        S->>N: Notify the on-call user (event incident.opened, kind nightshift)
        Note over S: Nothing is queued or executed
    end
    S->>P: Complete the triage record, audit nightshift.* events
    Note over S: First tick inside business hours
    S->>P: Handover report with id shift-<start>, written once
```

A suspended tenant is triaged and escalated with reason `tenant_suspended`. No runbook is queued and no approval use
is spent. If the analysis or the gateway fails, the incident is escalated. Any other failure after the reservation
completes the triage record with a pending decision, so the incident is never queued twice.

## Snowflake access request

```mermaid
sequenceDiagram
    actor B as Requester
    actor Q as Approver
    participant A as API
    participant P as PostgreSQL
    participant S as Scheduled worker
    participant X as Snowflake connector
    participant F as Snowflake
    B->>A: POST /v1/access-requests (scope, access mode, duration)
    A->>A: Access policy rules, connector plan_grant preview
    A->>P: Request stored, then pending approval
    Q->>A: POST /v1/access-requests/{id}/approve
    A->>A: Approver is a human with the approve permission and differs from the requester
    A->>P: Request becomes approved (the API runs no connector code)
    S->>P: Find approved requests (also retries after a connector outage)
    S->>X: apply_grant with the admin SecretRef resolved in the job
    X->>F: Create one dedicated role scoped to the request, no OWNERSHIP or admin grants
    S->>P: Grant active, expiry set
    loop Every tick
        S->>P: Process revokes, expiry and access reviews
        S->>X: revoke_grant when expired or revoke requested
    end
    B->>A: GET /v1/access-grants
```

`POST /v1/access-requests/{id}/reject` and `/revoke`, and `POST /v1/access-grants/{id}/review`, complete the lifecycle.
Rejection notices are stored per user (`GET /v1/access-notices`). The connector has been tested against a fake client
only.

## Promotion with the ServiceNow gate

```mermaid
sequenceDiagram
    actor B as Builder
    actor Q as Approver
    participant A as API
    participant G as Governance gate
    participant SN as ServiceNow
    participant W as Worker
    participant S as Scheduled worker
    B->>A: POST /v1/change-requests (Blueprint version, plan evidence)
    B->>A: Apply in the lower environment through the normal flow
    B->>A: POST /v1/change-requests/{id}/package
    A-->>B: Implementation package (plan, rollback, test evidence)
    B->>A: POST /v1/change-requests/{id}/ticket
    A->>SN: Create change ticket (Table API, host allowlist)
    Note over SN: CAB approves the ticket in ServiceNow
    B->>A: POST /v1/deployments/apply for the production environment
    A->>G: Predecessor applied with the same blueprint fingerprint?
    A->>G: N distinct approvers, change window open, no freeze
    A->>SN: Fetch ticket state, window and approval
    alt All checks pass
        G-->>A: Allowed
        A->>W: Enqueue apply
        S->>SN: Reconcile: update ticket with outcome and evidence link
        S->>A: Store evidence bundle (GET /v1/change-requests/{id}/evidence)
    else A check fails
        G-->>A: Unmet list
        A-->>B: Refused with governance_blocked, ticket_invalid or ticket_unverified
    end
    opt Emergency
        Q->>A: POST /v1/change-requests/{id}/break-glass (admin, with reason)
        Note over A,S: A post-change review is flagged, overdue ones are surfaced by the scheduled worker
    end
```

Governance is set per environment with `PUT /v1/governance/profiles/{environment_id}`, the promotion order with
`PUT /v1/projects/{id}/promotion-path`, freezes with `POST /v1/freezes`, and the ServiceNow integration with
`PUT /v1/integrations/servicenow`. The ServiceNow integration has been tested against a fake client only.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
