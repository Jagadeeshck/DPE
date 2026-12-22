# Governance Contract

- **Version:** 1.0.2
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
def check_apply(run_plan, approval, blueprint_version, action, gate=None) -> ApplyDecision: ...  # allowed, code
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


## Known limits (WS1)

- `can_apply` compares the supplied `blueprint_version` with the plan run's recorded version. It does not detect a newer blueprint version created after the plan; the run executes the planned blueprint record.
- Approval requires a stored policy evaluation for the plan run; a missing evaluation blocks approval (`policy_evaluation_missing`).
- `plan`, `apply` and `destroy` enforce the `concurrent_runs` quota atomically with the run insert (`runs.create(..., enforce_quota=True)`) in both repositories. The route also runs an early `check_quota` so a 429 comes before the account 409.
- 1.0.2: clarification only. Quota enforcement for runs is atomic in both repositories.
