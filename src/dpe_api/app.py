from __future__ import annotations

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException

from dpe.config import DPEConfigError, validate_config
from dpe.secrets import redact_sensitive_mapping
from dpe_api.dependencies import get_runner, get_store
from dpe_api.jobs import run_deployment_job
from dpe_api.models import (
    BlueprintValidateRequest,
    BlueprintValidateResponse,
    DeploymentCreateResponse,
    DeploymentLogResponse,
    DeploymentRequest,
    DeploymentStatusResponse,
    Project,
    ProjectCreateRequest,
    sanitize_run,
)
from dpe_api.store import InMemoryStore


def create_app() -> FastAPI:
    app = FastAPI(title="DPE API", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "dpe-api"}

    @app.post("/projects", response_model=Project)
    def create_project(payload: ProjectCreateRequest, store: InMemoryStore = Depends(get_store)) -> Project:
        return store.create_project(name=payload.name, description=payload.description)

    @app.get("/projects/{project_id}", response_model=Project)
    def get_project(project_id: str, store: InMemoryStore = Depends(get_store)) -> Project:
        project = store.get_project(project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    @app.post("/blueprints/validate", response_model=BlueprintValidateResponse)
    def validate_blueprint(payload: BlueprintValidateRequest) -> BlueprintValidateResponse:
        try:
            validate_config(payload.config)
            return BlueprintValidateResponse(valid=True, errors=[])
        except DPEConfigError as exc:
            return BlueprintValidateResponse(valid=False, errors=exc.errors)

    @app.post("/deployments/plan", response_model=DeploymentCreateResponse)
    def create_plan(payload: DeploymentRequest, background_tasks: BackgroundTasks, store: InMemoryStore = Depends(get_store), runner=Depends(get_runner)) -> DeploymentCreateResponse:
        _validate_create(payload, store)
        run = store.create_deployment_run(payload.project_id, "plan", redact_sensitive_mapping(payload.config))
        background_tasks.add_task(run_deployment_job, store, run.id, payload.config, "plan", runner, payload.working_dir)
        return DeploymentCreateResponse(id=run.id, status=run.status)

    @app.post("/deployments/apply", response_model=DeploymentCreateResponse)
    def create_apply(payload: DeploymentRequest, background_tasks: BackgroundTasks, store: InMemoryStore = Depends(get_store), runner=Depends(get_runner)) -> DeploymentCreateResponse:
        _validate_create(payload, store)
        run = store.create_deployment_run(payload.project_id, "apply", redact_sensitive_mapping(payload.config))
        background_tasks.add_task(run_deployment_job, store, run.id, payload.config, "apply", runner, payload.working_dir)
        return DeploymentCreateResponse(id=run.id, status=run.status)

    @app.get("/deployments/{deployment_id}", response_model=DeploymentStatusResponse)
    def get_deployment(deployment_id: str, store: InMemoryStore = Depends(get_store)) -> DeploymentStatusResponse:
        run = store.get_deployment_run(deployment_id)
        if not run:
            raise HTTPException(status_code=404, detail="Deployment not found")
        return DeploymentStatusResponse(deployment=sanitize_run(run))

    @app.get("/deployments/{deployment_id}/logs", response_model=DeploymentLogResponse)
    def get_deployment_logs(deployment_id: str, store: InMemoryStore = Depends(get_store)) -> DeploymentLogResponse:
        run = store.get_deployment_run(deployment_id)
        if not run:
            raise HTTPException(status_code=404, detail="Deployment not found")
        return DeploymentLogResponse(deployment_id=deployment_id, logs=run.logs)

    return app


def _validate_create(payload: DeploymentRequest, store: InMemoryStore) -> None:
    if not store.get_project(payload.project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        validate_config(payload.config)
    except DPEConfigError as exc:
        raise HTTPException(status_code=400, detail={"valid": False, "errors": exc.errors}) from exc


app = create_app()
