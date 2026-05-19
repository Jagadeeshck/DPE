from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from dpe_api.models import Approval, ApprovalStatus, AuditEvent, DeploymentRun, JobStatus, Project


class InMemoryStore:
    def __init__(self) -> None:
        self.projects: dict[str, Project] = {}
        self.deployments: dict[str, DeploymentRun] = {}
        self.approvals: dict[str, Approval] = {}
        self.audit_events: list[AuditEvent] = []

    def list_projects(self) -> list[Project]:
        return list(self.projects.values())

    def create_project(self, name: str, description: str = "") -> Project:
        now = datetime.now(UTC)
        project = Project(id=str(uuid4()), name=name, description=description, created_at=now, updated_at=now)
        self.projects[project.id] = project
        return project

    def get_project(self, project_id: str) -> Project | None:
        return self.projects.get(project_id)

    def create_deployment_run(self, project_id: str, action: str, config: dict, approval_id: str | None = None, plan_deployment_id: str | None = None, requested_by: str | None = None) -> DeploymentRun:
        now = datetime.now(UTC)
        run = DeploymentRun(id=str(uuid4()), project_id=project_id, action=action, status=JobStatus.queued, created_at=now, updated_at=now, config=config, approval_id=approval_id, plan_deployment_id=plan_deployment_id, requested_by=requested_by)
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

    def set_deployment_approval(self, run_id: str, approval_id: str) -> None:
        run = self.deployments[run_id]
        run.approval_id = approval_id
        run.updated_at = datetime.now(UTC)

    def create_approval(self, deployment_id: str, requested_by: str | None = None) -> Approval:
        approval = Approval(id=str(uuid4()), deployment_id=deployment_id, status=ApprovalStatus.pending, requested_at=datetime.now(UTC), requested_by=requested_by)
        self.approvals[approval.id] = approval
        return approval

    def get_approval(self, approval_id: str) -> Approval | None:
        return self.approvals.get(approval_id)

    def get_approval_for_deployment(self, deployment_id: str) -> Approval | None:
        return next((a for a in self.approvals.values() if a.deployment_id == deployment_id), None)

    def approve_deployment(self, deployment_id: str, approved_by: str | None = None, comment: str | None = None) -> Approval:
        approval = self.get_approval_for_deployment(deployment_id) or self.create_approval(deployment_id)
        approval.status = ApprovalStatus.approved
        approval.decided_at = datetime.now(UTC)
        approval.decided_by = approved_by
        approval.comment = comment or ""
        return approval

    def reject_deployment(self, deployment_id: str, rejected_by: str | None = None, comment: str | None = None) -> Approval:
        approval = self.get_approval_for_deployment(deployment_id) or self.create_approval(deployment_id)
        approval.status = ApprovalStatus.rejected
        approval.decided_at = datetime.now(UTC)
        approval.decided_by = rejected_by
        approval.comment = comment or ""
        return approval

    def append_audit_event(self, event: AuditEvent) -> AuditEvent:
        self.audit_events.append(event)
        return event

    def list_audit_events(self, project_id: str | None = None, deployment_id: str | None = None) -> list[AuditEvent]:
        events = self.audit_events
        if project_id:
            events = [e for e in events if e.project_id == project_id]
        if deployment_id:
            events = [e for e in events if e.deployment_id == deployment_id]
        return events


class FileStore(InMemoryStore):
    def __init__(self, state_path: str | None = None) -> None:
        super().__init__()
        path = state_path or os.getenv("DPE_API_STATE_PATH", "deploy_workdir/api/state.json")
        self.state_path = Path(path)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.state_path.exists():
            return
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.projects = {p["id"]: Project(**p) for p in data.get("projects", [])}
        self.deployments = {d["id"]: DeploymentRun(**d) for d in data.get("deployments", [])}
        self.approvals = {a["id"]: Approval(**a) for a in data.get("approvals", [])}
        self.audit_events = [AuditEvent(**e) for e in data.get("audit_events", [])]

    def _persist(self) -> None:
        payload = {
            "projects": [p.model_dump(mode="json") for p in self.projects.values()],
            "deployments": [d.model_dump(mode="json") for d in self.deployments.values()],
            "approvals": [a.model_dump(mode="json") for a in self.approvals.values()],
            "audit_events": [e.model_dump(mode="json") for e in self.audit_events],
        }
        self.state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def __getattribute__(self, name: str):
        attr = super().__getattribute__(name)
        if name in {"create_project", "create_deployment_run", "append_deployment_log", "update_deployment_status", "create_approval", "approve_deployment", "reject_deployment", "set_deployment_approval", "append_audit_event"} and callable(attr):
            def wrapped(*args, **kwargs):
                result = attr(*args, **kwargs)
                self._persist()
                return result
            return wrapped
        return attr
