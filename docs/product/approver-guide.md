# Approver guide
For users with the **approver** role or higher. You decide whether a planned change may be applied. **Approvals** and
**Governance** appear in the console menu only for approvers and admins.

## Approving a plan
1. Open **Approvals**, then the run. Read the plan (resources to add, change, destroy), the policy results and the cost
   estimate.
2. Approve (`POST /v1/deployments/{id}/approve`) or reject (`POST /v1/deployments/{id}/reject`). Approval needs a stored
   policy evaluation for the run. A blocking policy failure prevents approval.
3. An approval covers one action (apply or destroy), one plan run and the planned Blueprint version. If the Blueprint changes,
   the plan is stale (`409 plan_stale`) and needs a new plan and approval.
Rules that can stop an apply, all in one check (`can_apply`): `approval_required`, `plan_stale`, `governance_blocked`.
Production needs at least one approval, and the profile may require N distinct approvers (counted by user id). With
separation of duties on, the requester cannot approve.

## Governance profiles
Under **Governance**, per environment (`/v1/governance/profiles/{environment_id}`):
| Field | Effect |
|---|---|
| `required_approvals` | Number of distinct approvers. Production is floored at one |
| `allowed_windows` | Change windows (`daily`, `weekly` or none). Empty means always allowed |
| `freeze_active` | Blocks changes. Freezes are also set with `POST /v1/freezes` |
| `require_ticket` | Needs a ServiceNow ticket in state approved or scheduled, inside its planned time, linked to the DPE change request |
| `allow_standing_approvals` | Default false for production |
| `drift_schedule` | Cron expression for drift checks. Not run by the pilot scheduler, see below |
| `require_predecessor_applied` | The previous environment must have applied the same Blueprint content |
| `allow_external_write` | Allows write access to production external platforms |
The gate reports what is unmet: predecessor, approvals, window, freeze, ticket or policy.

## Change requests
**Governance > Change requests** lists them (`POST /v1/change-requests`, `GET /v1/change-requests/{id}`). A request shows its
unmet conditions. For ServiceNow, an implementation package is generated (`/v1/change-requests/{id}/package`) and a ticket is
created or attached (`POST /v1/change-requests/{id}/ticket`). Ticket errors give `ticket_invalid` or `ticket_unverified`.
When the apply run ends, the request closes and an **evidence bundle** (plan, policy, approvals, cost, logs, ticket,
checksum) is available at `GET /v1/change-requests/{id}/evidence`. Before closing it returns 404. Bundles are stored in
platform storage, not yet in your account.
ServiceNow is Preview and tested against a fake client only.

## Break-glass
For emergencies an admin can open a break-glass change (`POST /v1/change-requests/{id}/break-glass`) with a non-empty
reason. It needs one admin approval and the normal approved apply or destroy Approval. It skips the predecessor, approver
count, window, freeze and ticket conditions and overridable policy failures. It never skips rules marked non-overridable.
It creates a review task. A ticket reference must be recorded within `break_glass_ticket_hours` (tenant setting, default 24)
after the change closes. Otherwise the task becomes `overdue` and an audit event and notification are raised. Every use is
audited.

## Standing approvals
A standing approval is an advance approval for low-risk runbook actions, with an expiry and a maximum count. It is refused
(`409 standing_approval_prohibited`) where the profile has `allow_standing_approvals` false. `POST /v1/standing-approvals` creates one. The
scope needs environment ids, resource types and runbook ids, and the console form sends only environment ids, so create it
through the API.

Approvers and admins create them, for non-production environments whose profile allows them, with risk ceiling `low`,
an expiry in the future and `max_uses` of at least 1. An empty scope list covers nothing. Records are stored in
PostgreSQL. When an operator has turned Night_Shift on (`DPE_NIGHTSHIFT_ENABLED`) and the tenant has enabled it,
each runbook job spends exactly one use, even with several scheduled workers. The worker checks the approval again
(unexpired and in scope) before it runs the job. An incident without a covering approval is escalated to the on-call
user and nothing runs. A spent use is not refunded if queuing the job fails. Expire or delete an approval to stop
further use.

## Drift
Drift detection code exists and never applies, but nothing schedules it in this release, and findings are not exposed.
The console Drift page has no data source yet.

## Access requests
Under **Connectors**, approvers decide access requests (`POST /v1/access-requests/{id}/approve` and `/reject`) and complete
access reviews for grants in `review_due` (`POST /v1/access-grants/{id}/review`). Unreviewed grants are flagged.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
