"""Delivery events and security findings (requirements 19.1 to 19.12).

Neither model has a tenant field. The tenant is stamped by ``to_document(ctx)`` from the ``TenantContext``, so a
tenant id in a webhook or scan body can never select the tenant.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_obs.models import TENANT_FIELD

EventStatus = Literal["running", "succeeded", "failed", "cancelled"]
EventKind = Literal["pipeline", "deployment"]
Severity = Literal["critical", "high", "medium", "low", "info"]
FindingKind = Literal["sast", "dependency", "container", "iac", "secret"]
SEVERITY_ORDER: dict[str, int] = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
PRODUCTION_NAMES = frozenset({"prod", "production", "live"})
_MAX_TEXT = 500
_REDACTOR = Redactor()


def environment_type_for(name: str | None) -> str:
    """``production`` for the names prod, production and live (any case), else ``other``."""
    return "production" if (name or "").strip().lower() in PRODUCTION_NAMES else "other"


def parse_time(value: Any) -> datetime | None:
    """Parse ISO 8601, GitLab ``YYYY-MM-DD HH:MM:SS UTC`` and epoch milliseconds. Naive values count as UTC."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, bool):
        return None
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(" UTC"):
            text = text[:-4]
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _utc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    return _REDACTOR.scrub_text(str(text))[:_MAX_TEXT]


def stable_id(*parts: Any) -> str:
    """Deterministic 32 hex character id, so a redelivered webhook or re-imported report overwrites itself."""
    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return digest[:32]


class DeliveryEvent(BaseModel):
    """One pipeline run or deployment from a CI/CD system or from a DPE Deployment_Run."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    kind: EventKind = "pipeline"
    run_id: str
    project_id: str
    environment_id: str | None = None
    environment_type: str = "other"
    resource_id: str | None = None
    status: EventStatus
    pipeline: str | None = None
    branch: str | None = None
    commit: str | None = None
    commit_time: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    failure_step: str | None = None
    error: str | None = None
    approver: str | None = None
    change_request_id: str | None = None

    @field_validator("commit_time", "started_at", "finished_at", mode="before")
    @classmethod
    def _aware(cls, value: Any) -> Any:
        return _utc(value)

    @field_validator("error", "failure_step", mode="before")
    @classmethod
    def _redacted(cls, value: Any) -> Any:
        return _clean(value)

    @property
    def event_time(self) -> datetime | None:
        return self.finished_at or self.started_at

    @property
    def is_production_change(self) -> bool:
        return self.kind == "deployment" and self.environment_type == "production"

    def doc_id(self, ctx: TenantContext) -> str:
        return stable_id(ctx.tenant_id, self.source, self.project_id, self.kind, self.run_id)

    def to_document(self, ctx: TenantContext) -> dict[str, Any]:
        stamp = self.event_time
        document: dict[str, Any] = {
            "@timestamp": stamp.isoformat() if stamp else None,
            TENANT_FIELD: ctx.tenant_id,
            "dpe.project": self.project_id,
            "dpe.environment": self.environment_id,
            "dpe.environment_type": self.environment_type,
            "dpe.resource_id": self.resource_id,
            "delivery.source": self.source,
            "delivery.kind": self.kind,
            "delivery.run_id": self.run_id,
            "delivery.status": self.status,
            "delivery.pipeline": self.pipeline,
            "delivery.branch": self.branch,
            "delivery.commit": self.commit,
            "delivery.commit_time": self.commit_time.isoformat() if self.commit_time else None,
            "delivery.started_at": self.started_at.isoformat() if self.started_at else None,
            "delivery.finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "delivery.duration_seconds": self.duration_seconds,
            "delivery.failure_step": self.failure_step,
            "delivery.error": self.error,
            "delivery.approver": self.approver,
            "delivery.change_request_id": self.change_request_id,
        }
        return {key: value for key, value in document.items() if value is not None}

    @classmethod
    def from_document(cls, doc: dict[str, Any]) -> "DeliveryEvent":
        def get(key: str) -> Any:
            return doc.get(key)

        return cls(
            source=get("delivery.source"), kind=get("delivery.kind") or "pipeline", run_id=get("delivery.run_id"),
            project_id=get("dpe.project"), environment_id=get("dpe.environment"),
            environment_type=get("dpe.environment_type") or "other", resource_id=get("dpe.resource_id"),
            status=get("delivery.status"), pipeline=get("delivery.pipeline"), branch=get("delivery.branch"),
            commit=get("delivery.commit"), commit_time=parse_time(get("delivery.commit_time")),
            started_at=parse_time(get("delivery.started_at")), finished_at=parse_time(get("delivery.finished_at")),
            duration_seconds=get("delivery.duration_seconds"), failure_step=get("delivery.failure_step"),
            error=get("delivery.error"), approver=get("delivery.approver"),
            change_request_id=get("delivery.change_request_id"),
        )


class SecurityFinding(BaseModel):
    """One finding from a scanner report. Secret scanners contribute location and rule only, never the secret."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: str
    kind: FindingKind
    rule_id: str
    severity: Severity
    title: str
    location: str | None = None
    project_id: str
    environment_id: str | None = None
    resource_id: str | None = None
    observed_at: datetime

    @field_validator("observed_at", mode="before")
    @classmethod
    def _aware(cls, value: Any) -> Any:
        return _utc(value)

    @field_validator("title", "location", "rule_id", mode="before")
    @classmethod
    def _redacted(cls, value: Any) -> Any:
        return _clean(value)

    def doc_id(self, ctx: TenantContext) -> str:
        return stable_id(ctx.tenant_id, self.project_id, self.environment_id, self.tool, self.kind, self.rule_id,
                         self.location, self.title)

    def to_document(self, ctx: TenantContext) -> dict[str, Any]:
        document: dict[str, Any] = {
            "@timestamp": self.observed_at.isoformat(),
            TENANT_FIELD: ctx.tenant_id,
            "dpe.project": self.project_id,
            "dpe.environment": self.environment_id,
            "dpe.resource_id": self.resource_id,
            "security.tool": self.tool,
            "security.kind": self.kind,
            "security.rule_id": self.rule_id,
            "security.severity": self.severity,
            "security.title": self.title,
            "security.location": self.location,
        }
        return {key: value for key, value in document.items() if value is not None}

    @classmethod
    def from_document(cls, doc: dict[str, Any]) -> "SecurityFinding":
        return cls(
            tool=doc.get("security.tool"), kind=doc.get("security.kind"), rule_id=doc.get("security.rule_id"),
            severity=doc.get("security.severity"), title=doc.get("security.title"),
            location=doc.get("security.location"), project_id=doc.get("dpe.project"),
            environment_id=doc.get("dpe.environment"), resource_id=doc.get("dpe.resource_id"),
            observed_at=parse_time(doc.get("@timestamp")),
        )
