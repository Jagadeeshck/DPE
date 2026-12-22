"""Request bodies and response views of the access routes."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from dpe_store.models import SecretRef
from dpe_store.models_ext import AccessGrantRecord, AccessRequestRecord


class IntegrationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_ref: SecretRef
    config: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str | None = None


class AccessRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform_id: str = Field(min_length=1, max_length=64)
    access_mode: Literal["read", "write"]
    scope: dict[str, Any]
    justification: str = Field(min_length=1, max_length=2000)
    duration: str = Field(min_length=1, max_length=32)
    principal: str | None = Field(default=None, min_length=1, max_length=255)
    tenant_id: str | None = None


class DecisionIn(BaseModel):
    """Optional body of approve and reject. Other fields of the shared Decision schema are ignored."""
    model_config = ConfigDict(extra="ignore")
    comment: str = Field(default="", max_length=2000)
    tenant_id: str | None = None


def request_view(record: AccessRequestRecord) -> dict[str, Any]:
    """The contract view: ``plan_preview`` is the list of statements the connector would run."""
    body = record.model_dump(mode="json")
    preview = record.plan_preview
    body["plan_preview"] = list(preview.get("statements", [])) if preview else None
    return body


def grant_view(record: AccessGrantRecord) -> dict[str, Any]:
    return record.model_dump(mode="json")
