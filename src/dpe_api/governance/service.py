"""Governance service: builds gate snapshots from the repository and runs the governed apply check."""
from __future__ import annotations
from datetime import datetime
from typing import TYPE_CHECKING, Any
from fastapi import HTTPException, status
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_api.governance.apply_guard import (
    APPROVAL_REQUIRED,
    PLAN_STALE,
    ApplyDecision,
    GovernanceInput,
    check_apply,
)
from dpe_api.governance.gate import GovernanceGate, validate_break_glass
from dpe_api.governance.models import ApprovalFact, ChangeRequest, GovernanceProfile, TicketCheck
from dpe_api.governance.profiles import resolve_profile, with_freezes
from dpe_api.governance.promotion import PromotionService
from dpe_api.guards import not_found
from dpe_api.policy_engine import RULES_BY_ID
from dpe_api.tenant_state import TenantState
from dpe_store import ImmutableRecordError
from dpe_store.models import (
    TERMINAL_CHANGE_REQUEST_STATES,
    ApprovalDecision,
    ChangeRequestKind,
    ChangeRequestRecord,
    DeploymentRun,
    Environment,
    GovernanceProfileRecord,
    RunAction,
)
if TYPE_CHECKING:
    from dpe_api.governance.deps import GovernanceServices
_PROFILE_FIELDS = tuple(GovernanceProfile.model_fields)
def _error(code: int, name: str, message: str) -> HTTPException:
    return HTTPException(status_code=code, detail={"code": name, "message": message})
def profile_from_record(record: GovernanceProfileRecord | None) -> GovernanceProfile | None:
    if record is None:
        return None
    return GovernanceProfile(**{name: getattr(record, name) for name in _PROFILE_FIELDS})
class GovernanceService:
    def __init__(self, repo: Any, tenant_repo: Any, ctx: TenantContext, state: TenantState,
                 services: GovernanceServices, redactor: Redactor) -> None:
        self.repo = repo
        self.tenant_repo = tenant_repo
        self.ctx = ctx
        self.state = state
        self.services = services
        self.redactor = redactor
    # Profiles and snapshots --------------------------------------------------------------------------------
    def resolved_profile(self, environment: Environment) -> GovernanceProfile:
        """Environment profile, else tenant default, else built-in, with the production approval floor."""
        env_profile = profile_from_record(self.tenant_repo.governance_profiles.get(environment.id))
        tenant_default = profile_from_record(self.tenant_repo.governance_profiles.get(None))
        return resolve_profile(environment.type, env_profile, tenant_default)
    def effective_profile(self, environment: Environment, now: datetime | None = None) -> GovernanceProfile:
        """The resolved profile with active freezes folded in."""
        now = now or self.services.clock()
        return with_freezes(self.resolved_profile(environment), self.tenant_repo.freezes.list(), environment.id, now)
    def _separation_of_duties(self) -> bool:
        tenant = self.repo.platform.tenants.get(self.ctx.tenant_id)
        return bool(tenant is not None and tenant.settings.get("separation_of_duties"))
    def _usable(self, plan_run: DeploymentRun, change_request_id: str | None) -> ChangeRequestRecord | None:
        """A supplied change request counts only when it is open and belongs to this plan run."""
        if change_request_id is None:
            return None
        record = self.tenant_repo.change_requests.get(change_request_id)
        if (record is None or record.plan_run_id != plan_run.id or record.environment_id != plan_run.environment_id
                or record.state in TERMINAL_CHANGE_REQUEST_STATES):
            return None
        return record
    def _ticket_check(self, record: ChangeRequestRecord | None) -> TicketCheck:
        if record is None or not record.ticket_ref:
            return TicketCheck(status="absent")
        return TicketCheck(status="unverified")
    def snapshot(self, plan_run: DeploymentRun, record: ChangeRequestRecord | None, action: str) -> ChangeRequest:
        """Hydrate the gate input. Without a change request this is an implicit standard change."""
        promotion = PromotionService(self.tenant_repo)
        predecessor = promotion.predecessor(plan_run.project_id, plan_run.environment_id)
        approvals = tuple(ApprovalFact(approver_id=a.approver) for a in self.tenant_repo.approvals.list(plan_run.id)
                          if a.type.value == action and a.decision == ApprovalDecision.approved and a.approver)
        blocking = [r for r in self.state.get_evaluation(self.ctx.tenant_id, plan_run.id)
                    if not r["passed"] and r["severity"] == "blocking"]
        break_glass = record is not None and record.kind == ChangeRequestKind.break_glass
        return ChangeRequest(
            id=record.id if record else None,
            kind=record.kind if record else ChangeRequestKind.standard,
            environment_id=plan_run.environment_id,
            blueprint_version=plan_run.blueprint_version,
            requested_by=record.requested_by if record else plan_run.requested_by,
            predecessor_environment_id=predecessor,
            predecessor_applied_versions=promotion.applied_versions(predecessor) if predecessor else (),
            approvals=approvals,
            separation_of_duties=self._separation_of_duties(),
            ticket=self._ticket_check(record),
            blocking_policy_rule_ids=tuple(sorted({r["rule_id"] for r in blocking})),
            non_overridable_blocking_rule_ids=tuple(sorted({r["rule_id"] for r in blocking
                                                            if r["rule_id"] in RULES_BY_ID
                                                            and RULES_BY_ID[r["rule_id"]].non_overridable})),
            reason=record.reason if record else None,
            break_glass_admin_approved=bool(break_glass and record.break_glass_approved_by),
        )
    def unmet_conditions(self, record: ChangeRequestRecord) -> list[str]:
        """Unmet gate conditions of an open change request, for display. Terminal requests report none."""
        if record.state in TERMINAL_CHANGE_REQUEST_STATES:
            return []
        plan_run = self.tenant_repo.runs.get(record.plan_run_id)
        environment = self.tenant_repo.environments.get(record.environment_id)
        if plan_run is None or environment is None:
            return []
        now = self.services.clock()
        result = GovernanceGate().evaluate(self.snapshot(plan_run, record, RunAction.apply.value),
                                           self.effective_profile(environment, now), now)
        return list(result.unmet)
    # Apply path --------------------------------------------------------------------------------------------
    def governed_check_apply(self, plan_run: DeploymentRun | None, approval: Any | None, blueprint_version: int,
                             action: str, change_request_id: str | None = None) -> ApplyDecision:
        environment = self.tenant_repo.environments.get(plan_run.environment_id) if plan_run is not None else None
        if plan_run is None or environment is None:
            return check_apply(plan_run, approval, blueprint_version, action)
        record = self._usable(plan_run, change_request_id)
        now = self.services.clock()
        governance = GovernanceInput(self.snapshot(plan_run, record, action),
                                     self.effective_profile(environment, now), now)
        decision = check_apply(plan_run, approval, blueprint_version, action, governance=governance)
        if decision.code not in (APPROVAL_REQUIRED, PLAN_STALE):
            self.tenant_repo.audit.append("governance.gate_evaluated", "deployment_run", plan_run.id, {
                "action": action, "allowed": decision.allowed, "code": decision.code, "unmet": list(decision.unmet),
                "change_request_id": record.id if record else None, "kind": governance.cr.kind.value})
        return decision
    def after_apply_started(self, plan_run: DeploymentRun, apply_run: DeploymentRun, action: str,
                            change_request_id: str | None = None) -> None:
        record = self._usable(plan_run, change_request_id)
        if record is None:
            return
        if record.apply_run_id is None:
            self.tenant_repo.change_requests.update(record.id, apply_run_id=apply_run.id)
        if record.kind == ChangeRequestKind.break_glass:
            self.tenant_repo.audit.append("break_glass.apply", "change_request", record.id,
                                          {"run_id": apply_run.id, "action": action})
            self._notify("break_glass.apply", record, {"run_id": apply_run.id, "action": action})
    # Change requests ---------------------------------------------------------------------------------------
    def create_change_request(self, environment_id: str, plan_run_id: str, blueprint_version: int,
                              ticket_ref: str | None = None) -> ChangeRequestRecord:
        plan_run = self.tenant_repo.runs.get(plan_run_id)
        if plan_run is None or self.tenant_repo.environments.get(environment_id) is None:
            raise not_found()
        if plan_run.environment_id != environment_id or plan_run.action != RunAction.plan:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "plan_run_mismatch",
                         "The plan run is not a plan of this environment")
        if plan_run.blueprint_version != blueprint_version:
            raise _error(status.HTTP_409_CONFLICT, "plan_stale", "blueprint_version does not match the plan run")
        details = self.redactor.redact_mapping({
            "plan_summary": {"run_id": plan_run.id, "blueprint_id": plan_run.blueprint_id,
                             "blueprint_version": plan_run.blueprint_version, "status": plan_run.status.value},
            "policy_results": self.state.get_evaluation(self.ctx.tenant_id, plan_run.id),
            "cost_estimate": plan_run.outputs.get("cost_estimate"),
            "security_findings": [],
        })
        record = self.tenant_repo.change_requests.create(environment_id, plan_run_id, blueprint_version, details,
                                                         ticket_ref=ticket_ref)
        if record is None:
            raise not_found()
        return record
    def request_break_glass(self, change_request_id: str, reason: str | None) -> tuple[ChangeRequestRecord, Any]:
        """Admin approval and a non-blank reason are required. Creates the review task and the audit event."""
        if self.ctx.role != Role.admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role")
        if not validate_break_glass(reason, self.ctx.role):
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "reason_required", "A break-glass reason is required")
        record = self.tenant_repo.change_requests.get(change_request_id)
        if record is None:
            raise not_found()
        if record.state in TERMINAL_CHANGE_REQUEST_STATES:
            raise _error(status.HTTP_409_CONFLICT, "change_request_terminal", "The change request is closed")
        if record.kind == ChangeRequestKind.break_glass:
            raise _error(status.HTTP_409_CONFLICT, "break_glass_already_accepted",
                         "Break-glass was already accepted for this change request")
        try:
            result = self.tenant_repo.change_requests.accept_break_glass(
                change_request_id, self.redactor.redact_text(reason.strip()))
        except ImmutableRecordError:
            raise _error(status.HTTP_409_CONFLICT, "change_request_terminal", "The change request is closed") from None
        if result is None:
            raise not_found()
        self._notify("break_glass", result[0], {"review_task_id": result[1].id})
        return result
    def _notify(self, event: str, record: ChangeRequestRecord, extra: dict[str, Any]) -> None:
        payload = {"tenant_id": self.ctx.tenant_id, "change_request_id": record.id,
                   "environment_id": record.environment_id, "reason": record.reason, **extra}
        try:
            self.services.notifier.notify(event, payload)
        except Exception:  # a channel outage must not undo a recorded break-glass
            self.tenant_repo.audit.append("notification.failed", "change_request", record.id, {"event": event})
