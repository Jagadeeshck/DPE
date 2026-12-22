# Governance Contract

- **Version:** 1.1.1
- **Producer:** WS1 (`src/dpe_api/governance/`)
- **Consumers:** WS3 (enforces gate result before apply), WS7 (change windows suppress alerts, drift incidents, Night_Shift standing approvals), WS9
- **Requirements:** 10, 18, 19, 20, 16.7

## Interface

```python
class ChangeWindow(BaseModel):
    start: datetime; end: datetime; recurrence: str | None

class GovernanceProfile(BaseModel):
    required_approvals: int                 # N distinct approvers
    allowed_windows: list[ChangeWindow]     # empty = always allowed
    freeze_active: bool
    require_ticket: bool
    ticket_system: str | None               # "servicenow" | "jira" | None
    allow_standing_approvals: bool          # default False for production
    drift_schedule: str | None              # cron
    require_predecessor_applied: bool
    allow_external_write: bool = False

class GateResult(BaseModel):
    allowed: bool
    unmet: list[str]    # predecessor | approvals | window | freeze | ticket | policy

class GovernanceGate(Protocol):
    def evaluate(self, cr: ChangeRequest, profile: GovernanceProfile, now: datetime) -> GateResult: ...

class PromotionService:
    def predecessor(self, project_id: str, environment_id: str) -> str | None: ...
    def is_promotable(self, project_id: str, environment_id: str, blueprint_version: int) -> bool: ...

class TicketClient(Protocol):
    def create_change(self, pkg: ImplementationPackage) -> TicketRef: ...
    def get_change(self, ref: TicketRef) -> TicketState: ...
    def update_change(self, ref: TicketRef, outcome: ChangeOutcome) -> None: ...

def can_apply(run_plan, approval, blueprint_version, action) -> bool: ...
def check_apply(run_plan, approval, blueprint_version, action, gate=None,
                governance: GovernanceInput | None = None) -> ApplyDecision: ...  # allowed, code, unmet, detail

@dataclass(frozen=True)
class GovernanceInput:
    cr: ChangeRequest                       # frozen snapshot of the facts the gate needs (not the stored record)
    profile: GovernanceProfile              # resolved profile with active freezes folded in
    now: datetime
```

## Invariants

1. `GovernanceGate.evaluate` is a pure function of the change request, profile and clock. Apply is allowed if and only if `unmet` is empty.
2. `can_apply` requires: an approval exists, is approved, its type equals the action (`apply` or `destroy`), it references the plan run id, and the plan's Blueprint version equals the version being applied. It also calls the gate. Failure returns 409 `approval_required`, `plan_stale` or `governance_blocked`.
3. Distinct approvers are counted by user id. With separation of duties on, the requester is excluded.
4. The platform minimum for production is one approval. Tenants may tighten, never loosen below it.
5. The promotion path orders environments. When `require_predecessor_applied` is set, a Blueprint version can apply in an environment only if the same version was applied in the predecessor.
6. Production ticket gate: ticket state is `approved` or `scheduled` (tenant mapping allowed), `planned_start <= now <= planned_end`, and the ticket's `change_request_id` equals the DPE change request id. Otherwise 409 `ticket_invalid`. An unreachable ticket system gives `ticket_unverified` and blocks apply, except break-glass.
7. Break-glass is a `ChangeRequest` of kind `break_glass`. It skips predecessor, window and freeze checks. It requires an admin approval and a non-empty reason, and creates a `review_task`. It never skips blocking policy failures on rules marked `non_overridable`.
8. A standing approval is rejected (409 `standing_approval_prohibited`) for an environment whose profile sets `allow_standing_approvals=false`. Production defaults to false. Standing approvals have a risk ceiling of `low`, an expiry and a maximum count.
9. Evidence bundle on terminal state: JSON with plan, policy results, approvals, cost, logs, ticket. It is stored in the tenant account when available, otherwise in platform storage encrypted per tenant. The checksum is recorded. Bundles carry the KJC InfoTech notice.
10. Drift detection never applies. Drift in production creates an `Incident`.
11. Write access to production external platforms is allowed only when `allow_external_write=true`, otherwise 409 `external_write_prohibited`.
12. Every gate decision, approval, break-glass and freeze change appends an audit event.

## Change rules

See `README.md` common rules. Additionally:

- Adding an optional profile field with a safe default is minor.
- Adding or removing an item from `unmet` is major, because consumers and the UI branch on it.
- Any change that makes a gate more permissive needs approval from an admin-role code owner and a security reviewer.

## Change log

- 1.0.0: initial version.
- 1.0.1: add `check_apply`, the companion of `can_apply` that returns the 409 code (`approval_required`, `plan_stale`, `governance_blocked`). `can_apply` is `check_apply(...).allowed`. The gate is an optional hook.


- 1.0.2: clarification only. Quota enforcement for runs is atomic in both repositories.
- 1.1.0: additive. (1) `ChangeRequest` in `GovernanceGate.evaluate(cr, profile, now)` is a frozen snapshot type in `dpe_api.governance.models`, hydrated by `GovernanceService.snapshot`; the stored record is `ChangeRequestRecord` in `dpe_store`. (2) `GET/PUT /v1/governance/profiles/default` reads and writes the tenant default profile (an environment profile wins, then the tenant default, then the built-in default; production is floored at one approval at resolve time). (3) `ChangeWindow.recurrence` accepts `null`, `daily` and `weekly`; other values are rejected with 422. (4) `ticket_invalid` and `ticket_unverified` are 409 codes of apply when the only unmet condition is `ticket`. (5) `check_apply` takes an optional `GovernanceInput`; `ApplyDecision` gains `unmet` and `detail` with defaults. (6) `TicketClient.create_change(pkg, kind)` takes the change request kind (break-glass creates an emergency change) and `get_change` returns `None` for an unknown ticket. (7) `GovernanceProfile.drift_schedule` accepts five-field cron with `*`, `*/n`, `a`, `a-b` and `a,b` items (day of week 0-6, 7 is Sunday); an invalid value is rejected with 422. (8) Finalisation: `GovernanceService.finalize(change_request_id)` closes a change request whose apply run is terminal (`succeeded` is `applied`, `failed`, `cancelled`), stores the evidence bundle and, for production with a `ticket_ref`, posts the outcome to the ticket. It is called lazily by `GET /v1/change-requests/{id}` and `GET /v1/change-requests/{id}/evidence`. **Hand-off to WS3:** the worker should call `finalize` when an apply run ends. (9) `GET /v1/change-requests/{id}/evidence` returns `{checksum, content, notice}` after recomputing the checksum (404 until the change request is closed). (10) Additive routes not yet in `rest-api-v1.yaml`: `PUT /v1/integrations/servicenow`, `POST` and `GET /v1/change-requests/{id}/package`, `POST /v1/change-requests/{id}/ticket`, the evidence route and the default profile route.
- 1.1.1: clarification and additive behavior. (1) Finalisation moved out of the GET handlers: `GET /v1/change-requests/{id}` and `/evidence` are read-only. `POST /v1/deployments/apply` and `/destroy` run `finalize` as a background task after the run job when a change request is attached, and the worker (WS3) must call `finalize` for runs it executes. (2) `finalize` retries the ServiceNow outcome update of a closed production change request until the audit event `governance.ticket_updated` exists, so any later call completes a failed update. (3) Break-glass completion writes a `break_glass` audit event with `phase=completed` and notifies `break_glass.completed` from `finalize`. (4) Drift: the stored summary passes the `Redactor`, persistent drift in a production environment reuses its open Incident, and a failed check does not count as a check for the next due time. (5) `GET /v1/change-requests/{id}` serves a ticket check at most `ticket_cache_seconds` (15 s) old for `unmet_conditions`; the apply gate always checks live. (6) Package versions: the content version is checked against the store (`expected_version`, see repository 1.4.1).

## Hand-offs not yet wired (tracked, not done)
These behaviors exist as callable code and tests but nothing in the running system calls them yet. Requirements 18.11, 18.12 and 18.13 are met only when the owner wires them.
- WS3: call `GovernanceService.finalize(change_request_id)` when a worker-run apply or destroy ends, and again on a periodic tick to retry a failed ServiceNow update.
- WS3 and WS7: a scheduler that calls `DriftService.run_due(tenant_repo, runner, notifier)` per tenant, and a refresh-only `DriftRunner` (Terraform `plan -refresh-only`, never apply).
- WS1 follow-up: a read route for drift findings (`GET /v1/drift-findings`, tenant-bound) once the UI needs it.

## Known limits (WS1)

- Evidence bundles are stored in platform storage (the `evidence_bundles` table, row-level security per tenant, content redacted). Writing to the tenant's object storage and per-tenant encryption are not implemented.
- Drift detection records a finding and, for production, an Incident whose `source_ref` is `drift:<finding id>`; the finding's `incident_id` stays empty because findings are insert-only. Scheduling is a callable (`DriftService.run_due`); the runner and its caller belong to WS3 and WS7.
- The `security_findings` field of a change request is an empty list until WS7 ingests findings.
- `can_apply` compares the supplied `blueprint_version` with the plan run's recorded version. It does not detect a newer blueprint version created after the plan; the run executes the planned blueprint record.
- Approval requires a stored policy evaluation for the plan run; a missing evaluation blocks approval (`policy_evaluation_missing`).
- `plan`, `apply` and `destroy` enforce the `concurrent_runs` quota atomically with the run insert (`runs.create(..., enforce_quota=True)`) in both repositories. The route also runs an early `check_quota` so a 429 comes before the account 409.
