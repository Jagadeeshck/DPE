from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from dpe.secrets import redact_sensitive_mapping


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    failed = "failed"
    succeeded = "succeeded"
    cancelled = "cancelled"


class ApprovalStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class ProjectCreateRequest(BaseModel):
    name: str
    description: str = ""


class Project(BaseModel):
    id: str
    name: str
    description: str = ""
    created_at: datetime
    updated_at: datetime


class BlueprintValidateRequest(BaseModel):
    config: dict[str, Any]


class BlueprintValidationError(BaseModel):
    field: str
    message: str


class BlueprintValidateResponse(BaseModel):
    valid: bool
    errors: list[BlueprintValidationError]


class DeploymentRequest(BaseModel):
    project_id: str
    config: dict[str, Any]
    plan_deployment_id: str | None = None
    requested_by: str | None = None
    working_dir: str | None = None


class DeploymentRun(BaseModel):
    id: str
    project_id: str
    action: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    config: dict[str, Any]
    logs: list[str] = Field(default_factory=list)
    error: str | None = None
    outputs: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None
    plan_deployment_id: str | None = None
    requested_by: str | None = None


class Approval(BaseModel):
    id: str
    deployment_id: str
    status: ApprovalStatus
    requested_at: datetime
    decided_at: datetime | None = None
    requested_by: str | None = None
    decided_by: str | None = None
    comment: str = ""


class ApprovalDecisionRequest(BaseModel):
    decided_by: str | None = None
    comment: str = ""


class ApprovalResponse(BaseModel):
    approval: Approval


class DeploymentCreateResponse(BaseModel):
    id: str
    status: JobStatus


class DeploymentStatusResponse(BaseModel):
    deployment: DeploymentRun


class DeploymentLogResponse(BaseModel):
    deployment_id: str
    logs: list[str]


def sanitize_run(run: DeploymentRun) -> DeploymentRun:
    data = run.model_dump()
    data["config"] = redact_sensitive_mapping(data["config"])
    data["logs"] = ["[REDACTED]" if "secret" in m.lower() or "password" in m.lower() or "token" in m.lower() else m for m in data["logs"]]
    if data.get("error"):
        lower_error = str(data["error"]).lower()
        data["error"] = "[REDACTED]" if any(k in lower_error for k in ("secret", "password", "token", "key")) else data["error"]
    return DeploymentRun(**data)
