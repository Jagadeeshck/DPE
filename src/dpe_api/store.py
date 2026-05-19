from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from dpe_api.models import DeploymentRun, JobStatus, Project


class InMemoryStore:
    def __init__(self) -> None:
        self.projects: dict[str, Project] = {}
        self.deployments: dict[str, DeploymentRun] = {}

    def create_project(self, name: str, description: str = "") -> Project:
        now = datetime.now(UTC)
        project = Project(id=str(uuid4()), name=name, description=description, created_at=now, updated_at=now)
        self.projects[project.id] = project
        return project

    def get_project(self, project_id: str) -> Project | None:
        return self.projects.get(project_id)

    def create_deployment_run(self, project_id: str, action: str, config: dict) -> DeploymentRun:
        now = datetime.now(UTC)
        run = DeploymentRun(
            id=str(uuid4()),
            project_id=project_id,
            action=action,
            status=JobStatus.queued,
            created_at=now,
            updated_at=now,
            config=config,
        )
        self.deployments[run.id] = run
        return run

    def get_deployment_run(self, run_id: str) -> DeploymentRun | None:
        return self.deployments.get(run_id)

    def append_deployment_log(self, run_id: str, message: str) -> None:
        run = self.deployments[run_id]
        run.logs.append(message)
        run.updated_at = datetime.now(UTC)

    def update_deployment_status(self, run_id: str, status: JobStatus, error: str | None = None, outputs: dict | None = None) -> None:
        run = self.deployments[run_id]
        run.status = status
        run.updated_at = datetime.now(UTC)
        if error is not None:
            run.error = error
        if outputs is not None:
            run.outputs = outputs

    def get_deployment_logs(self, run_id: str) -> list[str]:
        return list(self.deployments[run_id].logs)
