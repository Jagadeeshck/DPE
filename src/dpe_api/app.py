from __future__ import annotations

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from dpe.config import DPEConfigError, validate_config
from dpe.secrets import redact_sensitive_mapping
from dpe_api.access import router as access_router
from dpe_api.audit import create_audit_event
from dpe_api.auth import AuthenticatedUser, Role, require_role
from dpe_api.blueprints import router as blueprints_router
from dpe_api.dependencies import get_runner, get_store, redactor
from dpe_api.incidents import router as incidents_router
from dpe_api.governance.routes import router as governance_router
from dpe_api.health import router as health_router
from dpe_api.jobs import run_deployment_job
from dpe_api.legacy_deprecation import LegacyDeprecationMiddleware
from dpe_api.auth_realms.routes import router as auth_realms_router
from dpe_api.models import (
    ApprovalResponse,
    AuditEventListResponse,
    AuditEventType,
    BlueprintValidateRequest,
    BlueprintValidateResponse,
    DeploymentCreateResponse,
    DeploymentLogResponse,
    DeploymentRequest,
    DeploymentStatusResponse,
    JobStatus,
    Project,
    ProjectCreateRequest,
    sanitize_run,
)
from dpe_api.policy import PolicyEvaluationResult, PolicySeverity, evaluate_deployment_policy
from dpe_api.policy_engine import router as policies_router
from dpe_api.quotas import QuotaExceeded, router as quotas_router
from dpe_api.routes_agents import router as agents_router
from dpe_api.routes_connections import router as connections_router
from dpe_api.routes_delivery import router as delivery_router
from dpe_api.routes_deployments import router as deployments_router
from dpe_api.routes_state_backends import router as state_backends_router
from dpe_api.routes_obs_reads import router as obs_reads_router
from dpe_api.routes_sre import router as sre_router
from dpe_api.routes_observability import router as observability_router
from dpe_api.routes_v1 import router as v1_router
from dpe_api.store import InMemoryStore
from dpe_api.telemetry import install_telemetry
from dpe_obs.backend import validate_observability_settings
from dpe_store import ConflictError, StoreError, TenantSuspendedError


class PolicyEvaluateRequest(BaseModel):
    config: dict
    action: str = "plan"


def create_app() -> FastAPI:
    validate_observability_settings()  # a bad DPE_OBSERVABILITY_BACKEND or DPE_ELASTICSEARCH_MODE stops startup
    app = FastAPI(title="DPE API", version="0.1.0")
    app.add_middleware(LegacyDeprecationMiddleware)
    app.include_router(v1_router)
    app.include_router(connections_router)
    app.include_router(state_backends_router)
    app.include_router(policies_router)
    app.include_router(quotas_router)
    app.include_router(deployments_router)
    app.include_router(incidents_router)
    app.include_router(access_router)
    app.include_router(governance_router)
    app.include_router(blueprints_router)
    app.include_router(health_router)
    app.include_router(observability_router)
    app.include_router(obs_reads_router)
    app.include_router(delivery_router)
    app.include_router(sre_router)
    app.include_router(agents_router)
    app.include_router(auth_realms_router)
    install_telemetry(app)

    @app.exception_handler(TenantSuspendedError)
    async def _suspended(_: Request, __: TenantSuspendedError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": "tenant_suspended"})

    @app.exception_handler(QuotaExceeded)
    async def _quota(_: Request, exc: QuotaExceeded) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": {
            "code": "quota_exceeded", "quota": exc.name, "limit": exc.limit, "message": f"Quota {exc.name} exceeded"}})

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": redactor.redact_text(str(exc))})

    @app.exception_handler(StoreError)
    async def _store_error(_: Request, exc: StoreError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": redactor.redact_text(str(exc))})

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # The default body echoes the submitted input, which may be a raw secret. Drop input and context.
        errors = [{"loc": e.get("loc"), "msg": redactor.redact_text(str(e.get("msg"))), "type": e.get("type")}
                  for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": redactor.redact_text(str(exc))})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "dpe-api"}

    @app.post("/projects", response_model=Project)
    def create_project(payload: ProjectCreateRequest, store: InMemoryStore = Depends(get_store), user: AuthenticatedUser = Depends(require_role(Role.builder, Role.admin))) -> Project:
        project = store.create_project(name=payload.name, description=payload.description)
        create_audit_event(store, AuditEventType.project_created, "Project created", actor=user.username, project_id=project.id, metadata={"name": project.name})
        return project


    @app.get("/projects/{project_id}", response_model=Project)
    def get_project(project_id: str, store: InMemoryStore = Depends(get_store), _: AuthenticatedUser = Depends(require_role(Role.viewer, Role.builder, Role.approver, Role.admin))) -> Project:
        project = store.get_project(project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    @app.post('/blueprints/validate', response_model=BlueprintValidateResponse)
    def validate_blueprint(payload: BlueprintValidateRequest, store: InMemoryStore = Depends(get_store), user: AuthenticatedUser = Depends(require_role(Role.builder, Role.admin))) -> BlueprintValidateResponse:
        try:
            validate_config(payload.config)
            response = BlueprintValidateResponse(valid=True, errors=[])
        except DPEConfigError as exc:
            response = BlueprintValidateResponse(valid=False, errors=exc.errors)
        create_audit_event(store, AuditEventType.blueprint_validated, "Blueprint validated", actor=user.username, metadata={"valid": response.valid, "error_count": len(response.errors)})
        return response

    @app.post('/policies/evaluate', response_model=PolicyEvaluationResult)
    def evaluate_policy(payload: PolicyEvaluateRequest, store: InMemoryStore = Depends(get_store), user: AuthenticatedUser = Depends(require_role(Role.builder, Role.approver, Role.admin))) -> PolicyEvaluationResult:
        result = evaluate_deployment_policy(payload.config, payload.action)
        create_audit_event(store, AuditEventType.policy_evaluated, "Policy evaluated", actor=user.username, metadata={"action": payload.action, "allowed": result.allowed, "findings": [f.model_dump() for f in result.findings]})
        return result

    @app.get('/audit/events', response_model=AuditEventListResponse)
    def get_audit_events(project_id: str | None = None, deployment_id: str | None = None, store: InMemoryStore = Depends(get_store), _: AuthenticatedUser = Depends(require_role(Role.viewer, Role.builder, Role.approver, Role.admin))) -> AuditEventListResponse:
        return AuditEventListResponse(events=store.list_audit_events(project_id=project_id, deployment_id=deployment_id))

    @app.post('/deployments/plan', response_model=DeploymentCreateResponse)
    def create_plan(payload: DeploymentRequest, background_tasks: BackgroundTasks, store: InMemoryStore = Depends(get_store), runner=Depends(get_runner), user: AuthenticatedUser = Depends(require_role(Role.builder, Role.admin))) -> DeploymentCreateResponse:
        _validate_create(payload, store)
        policy_result = evaluate_deployment_policy(payload.config, action="plan")
        if any(f.severity == PolicySeverity.blocking for f in policy_result.findings):
            raise HTTPException(status_code=409, detail=policy_result.model_dump())
        run = store.create_deployment_run(payload.project_id, 'plan', redact_sensitive_mapping(payload.config), requested_by=user.username)
        approval = store.create_approval(run.id, requested_by=user.username)
        store.set_deployment_approval(run.id, approval.id)
        create_audit_event(store, AuditEventType.deployment_plan_requested, "Deployment plan requested", actor=user.username, project_id=payload.project_id, deployment_id=run.id)
        background_tasks.add_task(run_deployment_job, store, run.id, payload.config, 'plan', runner, payload.working_dir)
        return DeploymentCreateResponse(id=run.id, status=run.status)

    @app.post('/deployments/apply', response_model=DeploymentCreateResponse)
    def create_apply(payload: DeploymentRequest, background_tasks: BackgroundTasks, store: InMemoryStore = Depends(get_store), runner=Depends(get_runner), user: AuthenticatedUser = Depends(require_role(Role.admin))) -> DeploymentCreateResponse:
        _validate_create(payload, store)
        policy_result = evaluate_deployment_policy(payload.config, action="apply")
        if any(f.severity == PolicySeverity.blocking for f in policy_result.findings):
            raise HTTPException(status_code=409, detail=policy_result.model_dump())
        if not payload.plan_deployment_id:
            raise HTTPException(status_code=400, detail='plan_deployment_id is required for apply')
        plan_run = store.get_deployment_run(payload.plan_deployment_id)
        if not plan_run or plan_run.action != 'plan':
            raise HTTPException(status_code=400, detail='Referenced plan deployment not found')
        if plan_run.status != JobStatus.succeeded:
            raise HTTPException(status_code=409, detail='Referenced plan deployment must be succeeded')
        approval = store.get_approval_for_deployment(plan_run.id)
        if not approval or approval.status.value != 'approved':
            raise HTTPException(status_code=409, detail='Referenced plan deployment must be approved')
        run = store.create_deployment_run(payload.project_id, 'apply', redact_sensitive_mapping(payload.config), plan_deployment_id=payload.plan_deployment_id, requested_by=user.username)
        create_audit_event(store, AuditEventType.deployment_apply_requested, "Deployment apply requested", actor=user.username, project_id=payload.project_id, deployment_id=run.id)
        background_tasks.add_task(run_deployment_job, store, run.id, payload.config, 'apply', runner, payload.working_dir)
        return DeploymentCreateResponse(id=run.id, status=run.status)

    @app.post('/deployments/{deployment_id}/approve', response_model=ApprovalResponse)
    def approve_deployment(deployment_id: str, store: InMemoryStore = Depends(get_store), user: AuthenticatedUser = Depends(require_role(Role.approver, Role.admin))) -> ApprovalResponse:
        deployment = store.get_deployment_run(deployment_id)
        if not deployment:
            raise HTTPException(status_code=404, detail='Deployment not found')
        if deployment.action != 'plan':
            raise HTTPException(status_code=400, detail='Only plan deployments can be approved')
        if deployment.status != JobStatus.succeeded:
            raise HTTPException(status_code=409, detail='Plan deployment must be succeeded before approval')
        result = store.approve_deployment(deployment_id, user.username, None)
        create_audit_event(store, AuditEventType.deployment_approved, "Deployment approved", actor=user.username, project_id=deployment.project_id, deployment_id=deployment_id)
        return ApprovalResponse(approval=result)

    @app.post('/deployments/{deployment_id}/reject', response_model=ApprovalResponse)
    def reject_deployment(deployment_id: str, store: InMemoryStore = Depends(get_store), user: AuthenticatedUser = Depends(require_role(Role.approver, Role.admin))) -> ApprovalResponse:
        deployment = store.get_deployment_run(deployment_id)
        if not deployment:
            raise HTTPException(status_code=404, detail='Deployment not found')
        if deployment.action != 'plan':
            raise HTTPException(status_code=400, detail='Only plan deployments can be rejected')
        result = store.reject_deployment(deployment_id, user.username, None)
        create_audit_event(store, AuditEventType.deployment_rejected, "Deployment rejected", actor=user.username, project_id=deployment.project_id, deployment_id=deployment_id)
        return ApprovalResponse(approval=result)

    @app.get('/deployments/{deployment_id}', response_model=DeploymentStatusResponse)
    def get_deployment(deployment_id: str, store: InMemoryStore = Depends(get_store), _: AuthenticatedUser = Depends(require_role(Role.viewer, Role.builder, Role.approver, Role.admin))) -> DeploymentStatusResponse:
        run = store.get_deployment_run(deployment_id)
        if not run:
            raise HTTPException(status_code=404, detail='Deployment not found')
        return DeploymentStatusResponse(deployment=sanitize_run(run))

    @app.get('/deployments/{deployment_id}/logs', response_model=DeploymentLogResponse)
    def get_deployment_logs(deployment_id: str, store: InMemoryStore = Depends(get_store), _: AuthenticatedUser = Depends(require_role(Role.viewer, Role.builder, Role.approver, Role.admin))) -> DeploymentLogResponse:
        run = store.get_deployment_run(deployment_id)
        if not run:
            raise HTTPException(status_code=404, detail='Deployment not found')
        return DeploymentLogResponse(deployment_id=deployment_id, logs=sanitize_run(run).logs)

    return app


def _validate_create(payload: DeploymentRequest, store: InMemoryStore) -> None:
    if not store.get_project(payload.project_id):
        raise HTTPException(status_code=404, detail='Project not found')
    try:
        validate_config(payload.config)
    except DPEConfigError as exc:
        raise HTTPException(status_code=400, detail={'valid': False, 'errors': exc.errors}) from exc


app = create_app()
