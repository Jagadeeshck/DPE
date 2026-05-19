# Security and governance

## Audit model

DPE persists first-class audit events for project creation, blueprint validation, policy evaluation, plan/apply requests, and approval decisions.

## Policy guardrails

`evaluate_deployment_policy` returns structured findings with severity (`info`, `warning`, `blocking`) and remediation guidance. Blocking findings are enforced on `/deployments/plan` and `/deployments/apply`.

## Secret redaction

Audit metadata is redacted before persistence. Keys containing `password`, `secret`, `token`, or `key` are persisted as `[REDACTED]`.

## RBAC, approvals, and policy

RBAC controls access to policy evaluation and audit views. The plan/apply approval gate remains the source of truth, while policy adds preflight blocking/warning checks.

## Future direction

Policy-as-code can evolve to external policy bundles and organization-wide governance profiles.
