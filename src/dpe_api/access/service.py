"""Access request lifecycle: submission, approval, governed grant job, revoke, expiry and access reviews.

Rules (plan decisions 10 to 16): a grant exists only after the tenant approver and, when the integration defines a
data owner, the data owner approved and nobody rejected. The requester can never approve or reject. The grant job
plans through the connector, checks the plan against the approved mode and scope, and only then applies it. A
connector that cannot use the admin credential returns the request to ``approved``. Every state change is audited
by the repository.

Process split: the API only changes state (``submit``, ``decide``, ``request_revoke``). Everything that builds a
connector or resolves a secret (``grant_approved``, ``run_grant``, ``process_revoke_requests``, ``sweep``,
``sweep_suspended``) runs on the worker through ``dpe_worker.scheduled.ScheduledTasks``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Literal

from pydantic import ValidationError

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus
from dpe_api.access.approvals import DATA_OWNER, TENANT_APPROVER, approval_status, check_plan_bounds, required_kinds
from dpe_api.access.connectors import (
    BoundSecretResolver,
    ConnectorProvider,
    InvalidIntegrationConfig,
    UnknownPlatform,
)
from dpe_api.access.duration import parse_duration
from dpe_api.access.policy import AccessSubject, ExternalWritePolicy, evaluate_access
from dpe_api.policy_engine import first_blocking
from dpe_connectors.contract import Connector
from dpe_connectors.models import (
    AccessGrant,
    AccessMode,
    AccessRequest,
    AccessScope,
    ConnectorError,
    ConnectorUnavailable,
    GrantPlan,
)
from dpe_store import ConflictError, InvalidTransitionError, TenantSuspendedError
from dpe_store.models_ext import AccessGrantRecord, AccessRequestRecord, ConnectorIntegration

logger = logging.getLogger(__name__)

GRANT_JOB_USER = "access-grant-job"
SCHEDULER_USER = "access-review-scheduler"
WORKER_USER = "access-worker"
EXTERNAL_PLATFORM = "external_platform"
DEFAULT_GRACE_DAYS = 7


class AccessError(Exception):
    """A refused operation. ``status`` is the HTTP status the routes map it to."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra


class AccessNotFound(Exception):
    """The request or grant does not exist for this tenant (also the answer for another tenant's id)."""


@dataclass
class SweepResult:
    expired: int = 0
    revoked: int = 0
    review_due: int = 0
    failed: int = 0


def system_ctx(tenant_id: str, status: TenantStatus, user_id: str = GRANT_JOB_USER) -> TenantContext:
    return TenantContext(tenant_id, user_id, Role.admin, status, ActorType.system)


def data_owner_of(integration: ConnectorIntegration | None) -> str | None:
    owner = integration.config.get("data_owner") if integration else None
    return owner if isinstance(owner, str) and owner else None


def is_production(integration: ConnectorIntegration | None) -> bool:
    """Production unless the integration explicitly says ``production: false``."""
    return integration is not None and integration.config.get("production") is not False


def _days_setting(settings: dict[str, Any], key: str) -> int | None:
    value = settings.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _plan_preview(plan: GrantPlan) -> dict[str, Any]:
    return {"role_name": plan.role_name, "statements": list(plan.statements),
            "privileges": [p.model_dump(mode="json") for p in plan.privileges]}


class AccessService:
    def __init__(self, repository: Any, provider: ConnectorProvider, resolver: SecretResolver, redactor: Redactor,
                 write_policy: ExternalWritePolicy, notifier: Any, clock: Callable[[], datetime]) -> None:
        self.repository = repository
        self.provider = provider
        self.resolver = resolver
        self.redactor = redactor
        self.write_policy = write_policy
        self.notifier = notifier
        self.clock = clock

    def for_job(self) -> AccessService:
        """A copy with its own redactor fork, so one worker job never shares scrubbing state with another."""
        return AccessService(self.repository, self.provider, self.resolver, self.redactor.fork(), self.write_policy,
                             self.notifier, self.clock)

    # -- helpers -----------------------------------------------------------------------------------------------------
    def _settings(self, ctx: TenantContext) -> dict[str, Any]:
        tenant = self.repository.platform.tenants.get(ctx.tenant_id)
        return dict(tenant.settings) if tenant is not None else {}

    def _review_interval(self, ctx: TenantContext) -> timedelta | None:
        days = _days_setting(self._settings(ctx), "access_review_interval_days")
        return timedelta(days=days) if days else None

    def _grace(self, ctx: TenantContext) -> timedelta:
        days = _days_setting(self._settings(ctx), "access_review_grace_days")
        return timedelta(days=DEFAULT_GRACE_DAYS if days is None else days)

    @staticmethod
    def _model(tenant_id: str, record: AccessRequestRecord, expires_at: datetime) -> AccessRequest:
        return AccessRequest(tenant_id=tenant_id, request_id=record.id, platform_id=record.platform_id,
                             mode=AccessMode(record.access_mode), scope=AccessScope.model_validate(record.scope),
                             expires_at=expires_at, principal=record.principal)

    # -- submission --------------------------------------------------------------------------------------------------
    def submit(self, ctx: TenantContext, platform_id: str, access_mode: str, scope: dict[str, Any],
               justification: str, duration: str, principal: str | None = None) -> AccessRequestRecord:
        try:
            capabilities = self.provider.capabilities(platform_id)
        except UnknownPlatform:
            raise AccessError(422, "unknown_platform", f"No connector is registered for {platform_id}") from None
        try:
            delta = parse_duration(duration)
        except ValueError as exc:
            raise AccessError(422, "invalid_duration", str(exc)) from None
        try:
            access_scope = AccessScope.model_validate(scope)
            mode = AccessMode(access_mode)
        except (ValidationError, ValueError):
            raise AccessError(422, "invalid_scope", "The scope must name at least one database, schema, table "
                                                    "or warehouse") from None
        tenant_repo = self.repository.for_tenant(ctx)
        integration = tenant_repo.connector_integrations.get(platform_id)
        results = evaluate_access(AccessSubject(
            platform_id=platform_id, mode=mode, scope=access_scope, supported_modes=capabilities.access_modes,
            integration_configured=integration is not None, production=is_production(integration),
            external_write_allowed=self.write_policy.allows(ctx, platform_id)))
        blocking = first_blocking(results)
        if blocking is not None:
            tenant_repo.audit.append("access_request.policy_blocked", "connector", platform_id,
                                     {"rule_id": blocking["rule_id"], "mode": mode.value})
            raise AccessError(409, "policy_blocking", blocking["message"], rule_id=blocking["rule_id"],
                              remediation=blocking["remediation"])
        record = tenant_repo.access_requests.create(platform_id, mode.value, access_scope.model_dump(mode="json"),
                                                    justification, duration, principal)
        preview = self._preview(ctx, tenant_repo, record, integration, delta)
        checked = tenant_repo.access_requests.set_state(record.id, "policy_checked", policy_results=results,
                                                        plan_preview=preview)
        return tenant_repo.access_requests.set_state(checked.id, "pending_approval")

    def _preview(self, ctx: TenantContext, tenant_repo: Any, record: AccessRequestRecord,
                 integration: ConnectorIntegration | None, delta: timedelta) -> dict[str, Any] | None:
        """Statements the grant would run, from the connector's pure ``plan_grant``. None when unavailable."""
        if integration is None:
            return None
        try:
            connector = self.provider.preview(record.platform_id, integration.config)
            request = self._model(ctx.tenant_id, record, self.clock() + delta)
            plan = connector.plan_grant(request)
            if check_plan_bounds(request, plan):
                raise ConnectorError("plan_out_of_bounds")
        except (ConnectorError, InvalidIntegrationConfig, ValueError) as exc:
            code = self._code(exc) if isinstance(exc, ConnectorError) else type(exc).__name__
            tenant_repo.audit.append("access_request.preview_unavailable", "access_request", record.id,
                                     {"reason": code})
            return None
        return _plan_preview(plan)

    # -- decisions ---------------------------------------------------------------------------------------------------
    def decide(self, ctx: TenantContext, request_id: str, decision: Literal["approved", "rejected"],
               comment: str = "") -> AccessRequestRecord:
        if ctx.actor_type == ActorType.agent:
            raise AccessError(403, "agents_cannot_approve", "Agents cannot approve or reject access requests")
        tenant_repo = self.repository.for_tenant(ctx)
        record = tenant_repo.access_requests.get(request_id)
        if record is None:
            raise AccessNotFound()
        if record.requested_by == ctx.user_id:
            raise AccessError(403, "separation_of_duties", "The requester cannot approve or reject the request")
        integration = tenant_repo.connector_integrations.get(record.platform_id)
        owner = data_owner_of(integration)
        if owner is not None and ctx.user_id == owner:
            kind = DATA_OWNER
        elif ctx.role in (Role.approver, Role.admin):
            kind = TENANT_APPROVER
        else:
            raise AccessError(403, "insufficient_role", "Approving needs the approver role or the data owner")
        if record.state != "pending_approval":
            raise AccessError(409, "invalid_state", f"The request is {record.state}, not pending_approval")
        comment = self.redactor.scrub_text(comment)
        try:
            updated = tenant_repo.access_requests.add_approval(request_id, kind, decision, comment)
        except ConflictError:
            raise AccessError(409, "already_decided", f"A {kind} decision is already recorded") from None
        except InvalidTransitionError:
            raise AccessError(409, "invalid_state", "The request is no longer pending_approval") from None
        if updated is None:
            raise AccessNotFound()
        status = approval_status(required_kinds(owner), updated.approvals)
        now = self.clock()
        if status == "rejected":
            reason = comment or f"Rejected by the {kind.replace('_', ' ')}"
            rejected = tenant_repo.access_requests.set_state(request_id, "rejected", reason=reason, decided_at=now)
            tenant_repo.access_notices.create(record.requested_by, request_id, "rejected", reason)
            self.notifier.notify(ctx, "access_request.rejected", {
                "request_id": request_id, "platform_id": record.platform_id, "requested_by": record.requested_by,
                "decided_by": ctx.user_id, "reason": reason})
            return rejected
        if status == "approved":
            return tenant_repo.access_requests.set_state(request_id, "approved", decided_at=now)
        return updated

    # -- grant job ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _was_approved(record: AccessRequestRecord) -> bool:
        decisions = record.approvals
        return (not any(a.decision == "rejected" for a in decisions)
                and any(a.kind == TENANT_APPROVER and a.decision == "approved" for a in decisions))

    def run_grant(self, ctx: TenantContext, request_id: str) -> AccessRequestRecord | None:
        """Governed grant job. Written as a plain function so a worker can run it later."""
        tenant_repo = self.repository.for_tenant(ctx)
        record = tenant_repo.access_requests.get(request_id)
        if record is None or record.state != "approved" or not self._was_approved(record):
            return record
        try:
            record = tenant_repo.access_requests.set_state(request_id, "granting")
        except (TenantSuspendedError, InvalidTransitionError):
            return record
        try:
            return self._grant(ctx, tenant_repo, record)
        except ConnectorUnavailable as exc:
            tenant_repo.audit.append("access_request.grant_unavailable", "access_request", request_id,
                                     {"reason": exc.code})
            return tenant_repo.access_requests.set_state(request_id, "approved")
        except ConnectorError as exc:
            return self._fail(tenant_repo, request_id, self._code(exc))
        except InvalidIntegrationConfig:
            return self._fail(tenant_repo, request_id, "invalid_integration")
        except Exception as exc:  # noqa: BLE001 - never echo the message, it may carry secret material
            logger.warning("access grant job failed: %s", type(exc).__name__)
            return self._fail(tenant_repo, request_id, "grant_failed")

    def _code(self, exc: ConnectorError) -> str:
        return self.redactor.scrub_text(exc.code)[:64]

    @staticmethod
    def _fail(tenant_repo: Any, request_id: str, reason: str) -> AccessRequestRecord | None:
        return tenant_repo.access_requests.set_state(request_id, "failed", reason=reason)

    def _grant(self, ctx: TenantContext, tenant_repo: Any, record: AccessRequestRecord) -> AccessRequestRecord | None:
        integration = tenant_repo.connector_integrations.get(record.platform_id)
        if integration is None:
            raise ConnectorUnavailable("integration is not configured")
        if record.access_mode == "write" and is_production(integration) and not self.write_policy.allows(
                ctx, record.platform_id):
            return self._fail(tenant_repo, record.id, "ACCESS_WRITE_PRODUCTION")
        connector = self.provider.build(record.platform_id, integration.config)
        now = self.clock()
        request = self._model(ctx.tenant_id, record, now + parse_duration(record.duration))
        plan = connector.plan_grant(request)
        if check_plan_bounds(request, plan):
            tenant_repo.audit.append("access_request.plan_rejected", "access_request", record.id,
                                     {"reason": "plan_out_of_bounds"})
            return self._fail(tenant_repo, record.id, "plan_out_of_bounds")
        resolver = BoundSecretResolver(self.resolver, ctx.tenant_id, self.redactor)
        result = connector.apply_grant(plan, integration.admin_ref, resolver)
        try:
            interval = self._review_interval(ctx)
            external_id = str(integration.config.get("account") or record.platform_id)
            resource = tenant_repo.platform_resources.register(
                EXTERNAL_PLATFORM, record.platform_id, external_id, f"{record.platform_id} {external_id}")
            grant = tenant_repo.access_grants.create(
                record.id, record.platform_id, record.access_mode, record.scope, plan.role_name, record.principal,
                list(plan.statements), plan.expires_at, next_review_at=now + interval if interval else None,
                resource_id=resource.id)
            return tenant_repo.access_requests.set_state(record.id, "active", grant_id=grant.id)
        except Exception:
            self._compensate(connector, result.grant, integration, resolver)
            raise

    @staticmethod
    def _compensate(connector: Connector, grant: AccessGrant, integration: ConnectorIntegration,
                    resolver: BoundSecretResolver) -> None:
        """The platform grant exists but DPE could not record it: take the permissions away again."""
        try:
            connector.revoke_grant(grant, integration.admin_ref, resolver)
        except Exception as exc:  # noqa: BLE001
            logger.warning("compensating revoke failed: %s", type(exc).__name__)

    # -- revoke, expiry, reviews -------------------------------------------------------------------------------------
    def _revoke_on_platform(self, ctx: TenantContext, tenant_repo: Any, grant: AccessGrantRecord) -> None:
        integration = tenant_repo.connector_integrations.get(grant.platform_id)
        if integration is None:
            raise ConnectorUnavailable("integration is not configured")
        try:
            connector = self.provider.build(grant.platform_id, integration.config)
        except InvalidIntegrationConfig:
            raise ConnectorError("invalid_integration") from None
        model = AccessGrant(tenant_id=ctx.tenant_id, request_id=grant.request_id, platform_id=grant.platform_id,
                            mode=AccessMode(grant.granted_mode), scope=AccessScope.model_validate(grant.granted_scope),
                            role_name=grant.role_name, expires_at=grant.expires_at, principal=grant.principal)
        connector.revoke_grant(model, integration.admin_ref, BoundSecretResolver(self.resolver, ctx.tenant_id,
                                                                                 self.redactor))

    def _end_grant(self, ctx: TenantContext, tenant_repo: Any, grant: AccessGrantRecord, final: str,
                   now: datetime) -> None:
        """Remove the permissions on the platform first, then record the end state. Raises ``ConnectorError``."""
        self._revoke_on_platform(ctx, tenant_repo, grant)
        tenant_repo.access_grants.set_state(grant.id, final, revoked_at=now)
        tenant_repo.access_requests.set_state(grant.request_id, final)

    def revoke(self, ctx: TenantContext, request_id: str) -> AccessRequestRecord:
        tenant_repo = self.repository.for_tenant(ctx)
        record = tenant_repo.access_requests.get(request_id)
        if record is None:
            raise AccessNotFound()
        if ctx.user_id != record.requested_by and ctx.role not in (Role.approver, Role.admin):
            raise AccessError(403, "insufficient_role", "Only the requester, an approver or an admin can revoke")
        grant = tenant_repo.access_grants.get_by_request(request_id)
        if record.state not in ("active", "review_due") or grant is None:
            raise AccessError(409, "invalid_state", f"The request is {record.state}, only active grants can be revoked")
        try:
            self._end_grant(ctx, tenant_repo, grant, "revoked", self.clock())
        except ConnectorUnavailable:
            raise AccessError(503, "connector_unavailable", "The platform credential cannot be used; try again "
                                                            "later") from None
        except ConnectorError as exc:
            raise AccessError(502, self._code(exc), "The platform did not accept the revocation") from None
        return tenant_repo.access_requests.get(request_id)

    def request_revoke(self, ctx: TenantContext, request_id: str) -> AccessRequestRecord:
        """API path of revoke: authorize and mark the grant. The worker removes the permissions on the platform."""
        tenant_repo = self.repository.for_tenant(ctx)
        record = tenant_repo.access_requests.get(request_id)
        if record is None:
            raise AccessNotFound()
        if ctx.user_id != record.requested_by and ctx.role not in (Role.approver, Role.admin):
            raise AccessError(403, "insufficient_role", "Only the requester, an approver or an admin can revoke")
        grant = tenant_repo.access_grants.get_by_request(request_id)
        if record.state not in ("active", "review_due") or grant is None:
            raise AccessError(409, "invalid_state", f"The request is {record.state}, only active grants can be revoked")
        try:
            tenant_repo.access_grants.request_revoke(grant.id)
        except InvalidTransitionError:
            raise AccessError(409, "invalid_state", "The grant can no longer be revoked") from None
        return tenant_repo.access_requests.get(request_id) or record

    # -- worker tasks (connector code and secret resolution run only here) -------------------------------------------
    def grant_approved(self, ctx: TenantContext) -> int:
        """Grant every ``approved`` request. This is also the retry after ``ConnectorUnavailable``, which puts the
        request back to ``approved``. Returns how many requests reached ``active``."""
        tenant_repo = self.repository.for_tenant(ctx)
        done = 0
        for record in tenant_repo.access_requests.list("approved"):
            result = self.run_grant(ctx, record.id)
            if result is not None and result.state == "active":
                done += 1
        return done

    def process_revoke_requests(self, ctx: TenantContext) -> int:
        """End the grants whose revoke was requested through the API. A connector failure is audited and retried on
        the next tick. Returns how many grants were revoked."""
        tenant_repo = self.repository.for_tenant(ctx)
        now = self.clock()
        done = 0
        for state in ("active", "review_due"):
            for grant in tenant_repo.access_grants.list(state):
                if grant.revoke_requested_at is None:
                    continue
                try:
                    self._end_grant(ctx, tenant_repo, grant, "revoked", now)
                except ConnectorError as exc:
                    tenant_repo.audit.append("access_grant.revoke_failed", "access_grant", grant.id,
                                             {"reason": self._code(exc)})
                    continue
                done += 1
        return done

    def sweep_suspended(self, ctx: TenantContext, now: datetime | None = None) -> SweepResult:
        """Suspended tenants: only remove permissions that are expired, unreviewed past the deadline or requested
        for revocation. The platform revoke is the effect; the store cannot be written while suspended, so the
        decision is recorded as one audit event per grant (``access_grant.suspended_revoked``) by the system job.
        The grant rows catch up on the first sweep after reinstatement."""
        now = now or self.clock()
        tenant_repo = self.repository.for_tenant(ctx)
        result = SweepResult()
        for grant in [*tenant_repo.access_grants.list("active"), *tenant_repo.access_grants.list("review_due")]:
            if grant.expires_at <= now:
                decision = "expired"
            elif grant.state == "review_due" and grant.review_deadline is not None and grant.review_deadline <= now:
                decision = "unreviewed"
            elif grant.revoke_requested_at is not None:
                decision = "revoke_requested"
            else:
                continue
            if any(e.action == "access_grant.suspended_revoked"
                   for e in tenant_repo.audit.list("access_grant", grant.id)):
                continue
            try:
                self._revoke_on_platform(ctx, tenant_repo, grant)
            except ConnectorError as exc:
                tenant_repo.audit.append("access_grant.revoke_failed", "access_grant", grant.id,
                                         {"reason": self._code(exc), "tenant_suspended": True})
                result.failed += 1
                continue
            tenant_repo.audit.append("access_grant.suspended_revoked", "access_grant", grant.id,
                                     {"decision": decision, "platform_id": grant.platform_id})
            if decision == "expired":
                result.expired += 1
            else:
                result.revoked += 1
        return result

    def complete_review(self, ctx: TenantContext, grant_id: str) -> AccessGrantRecord:
        tenant_repo = self.repository.for_tenant(ctx)
        grant = tenant_repo.access_grants.get(grant_id)
        if grant is None:
            raise AccessNotFound()
        if grant.state != "review_due":
            raise AccessError(409, "review_not_due", f"The grant is {grant.state}, not review_due")
        now = self.clock()
        interval = self._review_interval(ctx)
        updated = tenant_repo.access_grants.set_state(
            grant_id, "active", last_reviewed_at=now, review_deadline=None,
            next_review_at=now + interval if interval else None)
        tenant_repo.access_requests.set_state(grant.request_id, "active")
        return updated

    def sweep(self, ctx: TenantContext, now: datetime | None = None) -> SweepResult:
        """Expire, revoke unreviewed and flag due grants of one tenant."""
        now = now or self.clock()
        tenant_repo = self.repository.for_tenant(ctx)
        result = SweepResult()

        def end(grant: AccessGrantRecord, final: str) -> bool:
            try:
                self._end_grant(ctx, tenant_repo, grant, final, now)
            except ConnectorError as exc:
                tenant_repo.audit.append("access_grant.revoke_failed", "access_grant", grant.id,
                                         {"reason": self._code(exc)})
                result.failed += 1
                return False
            return True

        for grant in tenant_repo.access_grants.list():
            if grant.state in ("active", "review_due") and grant.expires_at <= now and end(grant, "expired"):
                result.expired += 1
        for grant in tenant_repo.access_grants.list("review_due"):
            if grant.review_deadline is not None and grant.review_deadline <= now and end(grant, "revoked"):
                result.revoked += 1
        grace = self._grace(ctx)
        for grant in tenant_repo.access_grants.list("active"):
            if grant.next_review_at is None or grant.next_review_at > now:
                continue
            deadline = now + grace
            tenant_repo.access_grants.set_state(grant.id, "review_due", review_deadline=deadline)
            tenant_repo.access_requests.set_state(grant.request_id, "review_due")
            self.notifier.notify(ctx, "access_review.due", {
                "grant_id": grant.id, "request_id": grant.request_id, "platform_id": grant.platform_id,
                "review_deadline": deadline.isoformat()})
            result.review_due += 1
        return result


class AccessReviewScheduler:
    """Walks the active tenants and sweeps their grants. Nothing starts it automatically: ops or the worker call
    ``run_once``. Suspended tenants are skipped because they cannot write."""

    def __init__(self, repository: Any, service: AccessService, clock: Callable[[], datetime]) -> None:
        self.repository = repository
        self.service = service
        self.clock = clock

    def run_once(self) -> dict[str, SweepResult]:
        now = self.clock()
        results: dict[str, SweepResult] = {}
        for tenant in self.repository.platform.tenants.list():
            if tenant.status == TenantStatus.suspended:
                continue
            try:
                results[tenant.id] = self.service.sweep(system_ctx(tenant.id, tenant.status, SCHEDULER_USER), now)
            except Exception as exc:  # noqa: BLE001 - one tenant must not stop the others
                logger.warning("access review sweep failed for tenant %s: %s", tenant.id, type(exc).__name__)
        return results
