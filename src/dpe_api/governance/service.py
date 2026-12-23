"""Governance service: builds gate snapshots from the repository and runs the governed apply check."""

from __future__ import annotations
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from fastapi import HTTPException, status
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_api.governance import evidence
from dpe_api.governance.apply_guard import (
    APPROVAL_REQUIRED,
    PLAN_STALE,
    ApplyDecision,
    GovernanceInput,
    check_apply,
)
from dpe_api.governance.gate import GovernanceGate, validate_break_glass
from dpe_api.governance.models import ApprovalFact, ChangeRequest, GateResult, GovernanceProfile, TicketCheck
from dpe_api.governance.profiles import resolve_profile, with_freezes
from dpe_api.governance.promotion import PromotionService, blueprint_fingerprint
from dpe_api.governance.servicenow.client import TicketSystemUnavailable
from dpe_api.governance.servicenow.gate import check_ticket
from dpe_api.governance.servicenow.mapping import SERVICENOW, ServiceNowMapping
from dpe_api.governance.servicenow.models import ChangeOutcome, TicketRef
from dpe_api.governance.servicenow.package import (
    BlueprintView,
    ImplementationPackage,
    ImplementationPackageBuilder,
    PackageInputs,
)
from dpe_api.guards import not_found
from dpe_api.policy_engine import RULES_BY_ID
from dpe_api.tenant_state import TenantState
from dpe_store import ConflictError, ImmutableRecordError
from dpe_store.models import (
    TERMINAL_CHANGE_REQUEST_STATES,
    ApprovalDecision,
    ChangeRequestKind,
    ChangeRequestRecord,
    ChangeRequestState,
    DeploymentRun,
    Environment,
    EnvironmentType,
    GovernanceProfileRecord,
    ImplementationPackageRecord,
    RunAction,
    RunStatus,
    TERMINAL_RUN_STATUSES,
)

if TYPE_CHECKING:
    from dpe_api.governance.deps import GovernanceServices
_PROFILE_FIELDS = tuple(GovernanceProfile.model_fields)
_PACKAGE_BUILD_ATTEMPTS = 3
DEFAULT_BREAK_GLASS_TICKET_HOURS = 24.0
TICKET_UPDATED = "governance.ticket_updated"
_OUTCOMES = {
    RunStatus.succeeded: ChangeRequestState.applied,
    RunStatus.failed: ChangeRequestState.failed,
    RunStatus.cancelled: ChangeRequestState.cancelled,
}


def _error(code: int, name: str, message: str) -> HTTPException:
    return HTTPException(status_code=code, detail={"code": name, "message": message})


def profile_from_record(record: GovernanceProfileRecord | None) -> GovernanceProfile | None:
    if record is None:
        return None
    return GovernanceProfile(**{name: getattr(record, name) for name in _PROFILE_FIELDS})


class GovernanceService:
    def __init__(
        self,
        repo: Any,
        tenant_repo: Any,
        ctx: TenantContext,
        state: TenantState,
        services: GovernanceServices,
        redactor: Redactor,
    ) -> None:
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
        profile = with_freezes(self.resolved_profile(environment), self.tenant_repo.freezes.list(), environment.id, now)
        if (
            environment.type == EnvironmentType.production
            and not profile.require_ticket
            and self.tenant_repo.integrations.get(SERVICENOW) is not None
        ):
            profile = profile.model_copy(update={"require_ticket": True, "ticket_system": SERVICENOW})
        return profile

    def _separation_of_duties(self) -> bool:
        tenant = self.repo.platform.tenants.get(self.ctx.tenant_id)
        return bool(tenant is not None and tenant.settings.get("separation_of_duties"))

    def _usable(self, plan_run: DeploymentRun, change_request_id: str | None) -> ChangeRequestRecord | None:
        """A supplied change request counts only when it is open and belongs to this plan run."""
        if change_request_id is None:
            return None
        record = self.tenant_repo.change_requests.get(change_request_id)
        if (
            record is None
            or record.plan_run_id != plan_run.id
            or record.environment_id != plan_run.environment_id
            or record.state in TERMINAL_CHANGE_REQUEST_STATES
        ):
            return None
        return record

    def _ticket_check(self, record: ChangeRequestRecord | None, cached: bool = False) -> TicketCheck:
        """Fetch the referenced ticket and run the pure ticket gate. An unreachable system gives ``unverified``.

        ``cached`` serves a recent result for display; the apply path always checks live.
        """
        if record is None or not record.ticket_ref:
            return TicketCheck(status="absent")
        if not cached:
            return self._live_ticket_check(record)
        key = (self.ctx.tenant_id, record.id, record.ticket_ref)
        hit = self.services.ticket_cache.get(key)
        if hit is not None and hit[0] > time.monotonic():
            return hit[1]
        check = self._live_ticket_check(record)
        self.services.ticket_cache[key] = (time.monotonic() + self.services.ticket_cache_seconds, check)
        return check

    def _live_ticket_check(self, record: ChangeRequestRecord) -> TicketCheck:
        client = self.services.ticket_client_factory(self.tenant_repo, self.ctx)
        if client is None:
            return check_ticket(None, record.id, self.services.clock(), reachable=False)
        integration = self.tenant_repo.integrations.get(SERVICENOW)
        mapping = ServiceNowMapping.from_config(integration.config) if integration is not None else None
        try:
            state = client.get_change(TicketRef(number=record.ticket_ref))
        except TicketSystemUnavailable:
            return check_ticket(None, record.id, self.services.clock(), mapping, reachable=False)
        return check_ticket(state, record.id, self.services.clock(), mapping)

    def snapshot(
        self,
        plan_run: DeploymentRun,
        record: ChangeRequestRecord | None,
        action: str,
        profile: GovernanceProfile | None = None,
        cached_ticket: bool = False,
    ) -> ChangeRequest:
        """Hydrate the gate input. Without a change request this is an implicit standard change.

        The ticket is fetched only when the profile requires one and the request is not a break-glass.
        """
        promotion = PromotionService(self.tenant_repo)
        predecessor = promotion.predecessor(plan_run.project_id, plan_run.environment_id)
        proposed = self.tenant_repo.blueprints.get(plan_run.blueprint_id)
        approvals = tuple(
            ApprovalFact(approver_id=a.approver)
            for a in self.tenant_repo.approvals.list(plan_run.id)
            if a.type.value == action and a.decision == ApprovalDecision.approved and a.approver
        )
        blocking = [
            r
            for r in self.state.get_evaluation(self.ctx.tenant_id, plan_run.id)
            if not r["passed"] and r["severity"] == "blocking"
        ]
        break_glass = record is not None and record.kind == ChangeRequestKind.break_glass
        return ChangeRequest(
            id=record.id if record else None,
            kind=record.kind if record else ChangeRequestKind.standard,
            environment_id=plan_run.environment_id,
            blueprint_version=plan_run.blueprint_version,
            requested_by=record.requested_by if record else plan_run.requested_by,
            predecessor_environment_id=predecessor,
            blueprint_fingerprint=blueprint_fingerprint(proposed.components, proposed.constraints) if proposed else "",
            predecessor_applied=promotion.applied_blueprints(predecessor) if predecessor else (),
            approvals=approvals,
            separation_of_duties=self._separation_of_duties(),
            ticket=(
                TicketCheck(status="absent")
                if break_glass or (profile is not None and not profile.require_ticket)
                else self._ticket_check(record, cached_ticket)
            ),
            blocking_policy_rule_ids=tuple(sorted({r["rule_id"] for r in blocking})),
            non_overridable_blocking_rule_ids=tuple(
                sorted(
                    {
                        r["rule_id"]
                        for r in blocking
                        if r["rule_id"] in RULES_BY_ID and RULES_BY_ID[r["rule_id"]].non_overridable
                    }
                )
            ),
            reason=record.reason if record else None,
            break_glass_admin_approved=bool(break_glass and record.break_glass_approved_by),
        )

    def unmet_conditions(self, record: ChangeRequestRecord) -> list[str]:
        """Unmet gate conditions of an open change request, for display. Terminal requests report none."""
        result = self.gate_result(record)
        return list(result.unmet) if result is not None else []

    def gate_result(self, record: ChangeRequestRecord) -> GateResult | None:
        """The gate result of an open change request for display, or None for a terminal or orphaned one."""
        if record.state in TERMINAL_CHANGE_REQUEST_STATES:
            return None
        plan_run = self.tenant_repo.runs.get(record.plan_run_id)
        environment = self.tenant_repo.environments.get(record.environment_id)
        if plan_run is None or environment is None:
            return None
        now = self.services.clock()
        profile = self.effective_profile(environment, now)
        snapshot = self.snapshot(plan_run, record, RunAction.apply.value, profile, cached_ticket=True)
        return GovernanceGate().evaluate(snapshot, profile, now)

    # Apply path --------------------------------------------------------------------------------------------
    def governed_check_apply(
        self,
        plan_run: DeploymentRun | None,
        approval: Any | None,
        blueprint_version: int,
        action: str,
        change_request_id: str | None = None,
    ) -> ApplyDecision:
        environment = self.tenant_repo.environments.get(plan_run.environment_id) if plan_run is not None else None
        if plan_run is None or environment is None:
            return check_apply(plan_run, approval, blueprint_version, action)
        record = self._usable(plan_run, change_request_id)
        now = self.services.clock()
        profile = self.effective_profile(environment, now)
        governance = GovernanceInput(self.snapshot(plan_run, record, action, profile), profile, now)
        decision = check_apply(plan_run, approval, blueprint_version, action, governance=governance)
        if decision.code not in (APPROVAL_REQUIRED, PLAN_STALE):
            self.tenant_repo.audit.append(
                "governance.gate_evaluated",
                "deployment_run",
                plan_run.id,
                {
                    "action": action,
                    "allowed": decision.allowed,
                    "code": decision.code,
                    "unmet": list(decision.unmet),
                    "change_request_id": record.id if record else None,
                    "kind": governance.cr.kind.value,
                },
            )
        return decision

    def after_apply_started(
        self, plan_run: DeploymentRun, apply_run: DeploymentRun, action: str, change_request_id: str | None = None
    ) -> str | None:
        """Link the apply run to its change request. Returns the change request id to finalize, or None.

        A production change without a usable change request gets one implicitly (it already passed the gate, ticket
        condition included), so every production change has an evidence bundle and a ticket link.
        """
        record = self._usable(plan_run, change_request_id) or self._implicit_change_request(plan_run)
        if record is None:
            return None
        if record.apply_run_id is None:
            self.tenant_repo.change_requests.update(record.id, apply_run_id=apply_run.id)
        if record.kind == ChangeRequestKind.break_glass:
            self.tenant_repo.audit.append(
                "break_glass.apply", "change_request", record.id, {"run_id": apply_run.id, "action": action}
            )
            self._notify("break_glass.apply", record, {"run_id": apply_run.id, "action": action})
        return record.id

    def _implicit_change_request(self, plan_run: DeploymentRun) -> ChangeRequestRecord | None:
        environment = self.tenant_repo.environments.get(plan_run.environment_id)
        if environment is None or environment.type != EnvironmentType.production:
            return None
        record = self.create_change_request(environment.id, plan_run.id, plan_run.blueprint_version)
        self.tenant_repo.audit.append(
            "governance.change_request_implicit", "change_request", record.id, {"plan_run_id": plan_run.id}
        )
        return record

    # Change requests ---------------------------------------------------------------------------------------
    def create_change_request(
        self, environment_id: str, plan_run_id: str, blueprint_version: int, ticket_ref: str | None = None
    ) -> ChangeRequestRecord:
        plan_run = self.tenant_repo.runs.get(plan_run_id)
        if plan_run is None or self.tenant_repo.environments.get(environment_id) is None:
            raise not_found()
        if plan_run.environment_id != environment_id or plan_run.action != RunAction.plan:
            raise _error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "plan_run_mismatch",
                "The plan run is not a plan of this environment",
            )
        if plan_run.blueprint_version != blueprint_version:
            raise _error(status.HTTP_409_CONFLICT, "plan_stale", "blueprint_version does not match the plan run")
        details = self.redactor.redact_mapping(
            {
                "plan_summary": {
                    "run_id": plan_run.id,
                    "blueprint_id": plan_run.blueprint_id,
                    "blueprint_version": plan_run.blueprint_version,
                    "status": plan_run.status.value,
                },
                "policy_results": self.state.get_evaluation(self.ctx.tenant_id, plan_run.id),
                "cost_estimate": plan_run.outputs.get("cost_estimate"),
                "security_findings": [],
            }
        )
        record = self.tenant_repo.change_requests.create(
            environment_id, plan_run_id, blueprint_version, details, ticket_ref=ticket_ref
        )
        if record is None:
            raise not_found()
        return record

    def request_break_glass(self, change_request_id: str, reason: str | None) -> tuple[ChangeRequestRecord, Any]:
        """Admin approval and a non-blank reason are required. Creates the review task and the audit event."""
        if self.ctx.role != Role.admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role")
        if not validate_break_glass(reason, self.ctx.role):
            raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, "reason_required", "A break-glass reason is required")
        record = self.tenant_repo.change_requests.get(change_request_id)
        if record is None:
            raise not_found()
        if record.state in TERMINAL_CHANGE_REQUEST_STATES:
            raise _error(status.HTTP_409_CONFLICT, "change_request_terminal", "The change request is closed")
        if record.kind == ChangeRequestKind.break_glass:
            raise _error(
                status.HTTP_409_CONFLICT,
                "break_glass_already_accepted",
                "Break-glass was already accepted for this change request",
            )
        try:
            result = self.tenant_repo.change_requests.accept_break_glass(
                change_request_id, self.redactor.redact_text(reason.strip())
            )
        except ImmutableRecordError:
            raise _error(status.HTTP_409_CONFLICT, "change_request_terminal", "The change request is closed") from None
        if result is None:
            raise not_found()
        self._notify("break_glass", result[0], {"review_task_id": result[1].id})
        return result

    # Implementation package and ticket --------------------------------------------------------------------
    def _blueprint_view(self, blueprint: Any) -> BlueprintView:
        return BlueprintView(
            version=blueprint.version, components=blueprint.components, constraints=blueprint.constraints
        )

    def _package_inputs(self, record: ChangeRequestRecord, version: int) -> PackageInputs:
        plan_run = self.tenant_repo.runs.get(record.plan_run_id)
        environment = self.tenant_repo.environments.get(record.environment_id)
        blueprint = self.tenant_repo.blueprints.get(plan_run.blueprint_id) if plan_run is not None else None
        if plan_run is None or environment is None or blueprint is None:
            raise not_found()
        promotion = PromotionService(self.tenant_repo)
        earlier = [v for v in promotion.applied_versions(environment.id) if v < blueprint.version]
        previous = self.tenant_repo.blueprints.get_version(environment.id, earlier[-1]) if earlier else None
        predecessor_id = promotion.predecessor(plan_run.project_id, environment.id)
        predecessor = self.tenant_repo.environments.get(predecessor_id) if predecessor_id else None
        runs, results = [], []
        if predecessor is not None:
            succeeded = self.tenant_repo.runs.list(environment_id=predecessor.id, status=RunStatus.succeeded)
            ordered = sorted(succeeded, key=lambda r: (r.blueprint_version, r.created_at, r.id))
            runs = [
                {"run_id": r.id, "action": r.action.value, "blueprint_version": r.blueprint_version}
                for r in ordered[-10:]
            ]
            plans = [r for r in ordered if r.action == RunAction.plan]
            if plans:
                results = [
                    {k: r.get(k) for k in ("rule_id", "severity", "passed", "message")}
                    for r in self.state.get_evaluation(self.ctx.tenant_id, plans[-1].id)
                ]
        details = record.details
        return PackageInputs(
            change_request_id=record.id,
            version=version,
            environment_name=environment.name,
            environment_type=environment.type.value,
            blueprint=self._blueprint_view(blueprint),
            previous_blueprint=self._blueprint_view(previous) if previous is not None else None,
            plan_summary=details.get("plan_summary") or {},
            policy_results=details.get("policy_results") or [],
            cost_estimate=details.get("cost_estimate"),
            predecessor_environment_name=predecessor.name if predecessor is not None else None,
            predecessor_runs=runs,
            predecessor_policy_results=results,
        )

    def build_package(self, record: ChangeRequestRecord) -> ImplementationPackageRecord:
        """Build and store the next package version for the change request."""
        stored = None
        for _ in range(_PACKAGE_BUILD_ATTEMPTS):
            latest = self.tenant_repo.packages.latest(record.id)
            version = latest.version + 1 if latest else 1
            pkg = ImplementationPackageBuilder(self.redactor).build(self._package_inputs(record, version))
            try:  # the store refuses the row when a concurrent build took this version, so content and record agree
                stored = self.tenant_repo.packages.create(
                    record.id, pkg.to_table_json(), pkg.checksum(), expected_version=version
                )
            except ConflictError:
                continue
            break
        if stored is None:
            raise not_found()
        if record.ticket_ref:
            stored = self.tenant_repo.packages.set_ticket_ref(stored.id, record.ticket_ref) or stored
        return stored

    def attach_ticket(self, record: ChangeRequestRecord, ticket_ref: str | None) -> ChangeRequestRecord:
        """Attach ``ticket_ref``, or create the ticket through the tenant's ticket client."""
        if ticket_ref is None:
            client = self.services.ticket_client_factory(self.tenant_repo, self.ctx)
            if client is None:
                raise _error(
                    status.HTTP_409_CONFLICT,
                    "integration_not_configured",
                    "No ticket system is configured for this tenant",
                )
            package = self.tenant_repo.packages.latest(record.id) or self.build_package(record)
            try:
                ref = client.create_change(ImplementationPackage.model_validate(package.content), record.kind)
            except TicketSystemUnavailable:
                raise _error(
                    status.HTTP_409_CONFLICT, "ticket_unverified", "The ticket system could not be reached"
                ) from None
            ticket_ref = ref.number
        if record.state in TERMINAL_CHANGE_REQUEST_STATES and record.kind == ChangeRequestKind.break_glass:
            return self._record_post_change_ticket(record, ticket_ref)
        try:
            updated = self.tenant_repo.change_requests.update(record.id, ticket_ref=ticket_ref)
        except ImmutableRecordError:
            raise _error(status.HTTP_409_CONFLICT, "change_request_terminal", "The change request is closed") from None
        if updated is None:
            raise not_found()
        latest = self.tenant_repo.packages.latest(record.id)
        if latest is not None:
            self.tenant_repo.packages.set_ticket_ref(latest.id, ticket_ref)
        return updated

    def _break_glass_ticket_hours(self) -> float:
        """Tenant setting ``break_glass_ticket_hours``: time after the change to record a ticket (default 24)."""
        tenant = self.repo.platform.tenants.get(self.ctx.tenant_id)
        value = tenant.settings.get("break_glass_ticket_hours") if tenant is not None else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            return DEFAULT_BREAK_GLASS_TICKET_HOURS
        return float(value)

    def _record_post_change_ticket(self, record: ChangeRequestRecord, ticket_ref: str) -> ChangeRequestRecord:
        """A closed break-glass change request is immutable, so the ticket is recorded on its review task."""
        tasks = self.tenant_repo.review_tasks.list(record.id)
        if not tasks:
            raise not_found()
        self.tenant_repo.review_tasks.set_ticket_ref(tasks[0].id, ticket_ref)
        self.tenant_repo.audit.append(
            "break_glass.ticket_recorded", "change_request", record.id, {"ticket_ref": ticket_ref}
        )
        latest = self.tenant_repo.packages.latest(record.id)
        if latest is not None:
            self.tenant_repo.packages.set_ticket_ref(latest.id, ticket_ref)
        return record

    def flag_overdue_ticket(self, record: ChangeRequestRecord) -> bool:
        """Flag the review task of a closed break-glass change request that still has no ticket after the limit.

        Idempotent: only an ``open`` task without a ticket moves to ``overdue``. Returns True when it flagged.
        """
        if record.kind != ChangeRequestKind.break_glass or record.state not in TERMINAL_CHANGE_REQUEST_STATES:
            return False
        if record.ticket_ref:
            return False
        due = record.updated_at + timedelta(hours=self._break_glass_ticket_hours())
        if self.services.clock() < due:
            return False
        for task in self.tenant_repo.review_tasks.list(record.id):
            if task.state != "open" or task.ticket_ref:
                continue
            self.tenant_repo.review_tasks.set_state(task.id, "overdue")
            self.tenant_repo.audit.append(
                "break_glass.ticket_overdue",
                "change_request",
                record.id,
                {"review_task_id": task.id, "due_at": due.isoformat()},
            )
            self._notify("break_glass.ticket_overdue", record, {"review_task_id": task.id})
            return True
        return False

    def reconcile(self) -> int:
        """Finish pending governance work of this tenant. Idempotent; returns the number of items it touched.

        - closes change requests whose apply run ended (evidence bundle, ServiceNow outcome update),
        - retries ServiceNow outcome updates that did not succeed,
        - flags break-glass review tasks that are overdue for a ticket reference.

        The apply route runs it after every governed apply, and the worker (WS3) runs it on a periodic tick.
        """
        updated = {e.resource_id for e in self.tenant_repo.audit.list("change_request") if e.action == TICKET_UPDATED}
        touched = 0
        for record in self.tenant_repo.change_requests.list():
            if record.state not in TERMINAL_CHANGE_REQUEST_STATES:
                if record.apply_run_id is not None:
                    before = record.state
                    after = self.finalize(record.id)
                    touched += int(after is not None and after.state != before)
                continue
            if self._retry_ticket_update(record, updated):
                touched += 1
            if self.flag_overdue_ticket(record):
                touched += 1
        return touched

    # Finalisation and evidence ----------------------------------------------------------------------------
    def finalize(self, change_request_id: str) -> ChangeRequestRecord | None:
        """Close an open change request whose apply run is terminal and store its evidence bundle.

        Safe to call repeatedly: a still running change request is returned unchanged, and a closed one is returned
        after a retry of its ServiceNow outcome update when that update has not succeeded yet. The apply route calls
        this when the apply run ends; the worker (WS3) calls it for runs it executes. GET handlers never call it.
        """
        record = self.tenant_repo.change_requests.get(change_request_id)
        if record is None or record.apply_run_id is None:
            return record
        if record.state in TERMINAL_CHANGE_REQUEST_STATES:
            self._retry_ticket_update(record)
            self.flag_overdue_ticket(record)
            return record
        apply_run = self.tenant_repo.runs.get(record.apply_run_id)
        if apply_run is None or apply_run.status not in TERMINAL_RUN_STATUSES:
            return record
        outcome = _OUTCOMES[apply_run.status]
        stored = self.tenant_repo.evidence.get_for(record.id) or self._store_evidence(record, apply_run)
        try:
            closed = self.tenant_repo.change_requests.close(
                record.id, outcome, f"evidence_bundles/{stored.id}", stored.checksum
            )
        except ImmutableRecordError:  # a concurrent finalize closed it first
            return self.tenant_repo.change_requests.get(record.id)
        if closed is None:
            return None
        if closed.kind == ChangeRequestKind.break_glass:
            self._break_glass_completed(closed, outcome, apply_run)
        self._update_ticket(closed, outcome, stored.checksum)
        return closed

    def _break_glass_completed(
        self, record: ChangeRequestRecord, outcome: ChangeRequestState, apply_run: DeploymentRun
    ) -> None:
        """Requirement 18.10: the break_glass audit event and the notification when the apply completes."""
        extra = {"run_id": apply_run.id, "phase": "completed", "outcome": outcome.value}
        self.tenant_repo.audit.append("break_glass", "change_request", record.id, extra)
        self._notify("break_glass.completed", record, extra)

    def _retry_ticket_update(self, record: ChangeRequestRecord, updated_ids: set[str] | None = None) -> bool:
        """Repeat the outcome update of a closed production change whose earlier update did not succeed."""
        if not record.ticket_ref or record.evidence_checksum is None:
            return False
        if updated_ids is not None:
            if record.id in updated_ids:
                return False
        elif any(e.action == TICKET_UPDATED for e in self.tenant_repo.audit.list("change_request", record.id)):
            return False
        environment = self.tenant_repo.environments.get(record.environment_id)
        if environment is None or environment.type != EnvironmentType.production:
            return False
        return self._update_ticket(record, record.state, record.evidence_checksum)

    def finalize_quietly(self, change_request_id: str) -> None:
        """``finalize`` and ``reconcile`` for a background task: a failure is audited and the next sweep retries."""
        try:
            self.finalize(change_request_id)
            self.reconcile()
        except Exception as exc:  # the apply outcome is already recorded on the run
            self.tenant_repo.audit.append(
                "governance.finalize_failed", "change_request", change_request_id, {"error_type": type(exc).__name__}
            )

    def _store_evidence(self, record: ChangeRequestRecord, apply_run: DeploymentRun) -> Any:
        plan_run = self.tenant_repo.runs.get(record.plan_run_id)
        if plan_run is None:
            raise not_found()
        tenant_id = self.ctx.tenant_id
        results = self.state.get_evaluation(tenant_id, plan_run.id) or record.details.get("policy_results") or []
        logs = [
            {"run_id": run.id, "action": run.action.value, **line}
            for run in (plan_run, apply_run)
            for line in self.state.logs(tenant_id, run.id)
        ]
        ticket = {"ref": record.ticket_ref, "system": SERVICENOW} if record.ticket_ref else None
        bundle = evidence.build(
            record,
            plan_run,
            self.tenant_repo.approvals.list(plan_run.id),
            results,
            record.details.get("cost_estimate"),
            logs,
            ticket,
            self.redactor,
        )
        try:
            stored = self.tenant_repo.evidence.create(record.id, bundle.content, bundle.checksum)
        except ConflictError:  # a concurrent finalize stored it first
            stored = self.tenant_repo.evidence.get_for(record.id)
        if stored is None:
            raise not_found()
        return stored

    def _update_ticket(self, record: ChangeRequestRecord, outcome: ChangeRequestState, checksum: str) -> bool:
        """Post the outcome to the ticket of a production change. A ticket-system failure never undoes the close.

        Success is recorded as ``governance.ticket_updated``; without it a later ``finalize`` retries the update.
        Returns True when a call to the ticket system was attempted (it may have failed), False when there was none.
        """
        environment = self.tenant_repo.environments.get(record.environment_id)
        if environment is None or environment.type != EnvironmentType.production or not record.ticket_ref:
            return False
        try:
            client = self.services.ticket_client_factory(self.tenant_repo, self.ctx)
            if client is None:
                return False
            summary = self.redactor.redact_text(f"DPE apply {outcome.value}; evidence sha256 {checksum}")
            client.update_change(
                TicketRef(number=record.ticket_ref),
                ChangeOutcome(
                    status=outcome.value, summary=summary, evidence_link=f"/v1/change-requests/{record.id}/evidence"
                ),
            )
            self.tenant_repo.audit.append(
                TICKET_UPDATED, "change_request", record.id, {"ticket_ref": record.ticket_ref, "outcome": outcome.value}
            )
        except Exception as exc:  # TicketSystemUnavailable, a missing secret backend or an unexpected client error
            self.tenant_repo.audit.append(
                "governance.ticket_update_failed",
                "change_request",
                record.id,
                {"ticket_ref": record.ticket_ref, "error_type": type(exc).__name__},
            )
        return True

    def _notify(self, event: str, record: ChangeRequestRecord, extra: dict[str, Any]) -> None:
        payload = {
            "tenant_id": self.ctx.tenant_id,
            "change_request_id": record.id,
            "environment_id": record.environment_id,
            "reason": record.reason,
            **extra,
        }
        try:
            self.services.notifier.notify(event, payload)
        except Exception:  # a channel outage must not undo a recorded break-glass
            self.tenant_repo.audit.append("notification.failed", "change_request", record.id, {"event": event})
