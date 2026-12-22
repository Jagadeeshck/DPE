"""Models shared by the observability gateway (docs/contracts/observability-gateway.md)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, field_validator

T = TypeVar("T")

ObservabilityStatus = Literal["ok", "degraded", "unsupported_version"]
HealthState = Literal["healthy", "degraded", "unhealthy", "unknown"]

_FIELD_RE = re.compile(r"^[A-Za-z_@][A-Za-z0-9_.@-]{0,127}\Z")
TENANT_FIELD = "dpe.tenant"


class GatewayResult(BaseModel, Generic[T]):
    data: T | None = None
    observability_status: ObservabilityStatus = "ok"


class Evidence(BaseModel):
    source: str
    observed_at: datetime
    metric: str
    value: float | str | None = None


class Observation(BaseModel):
    source: str
    metric: str
    observed_at: datetime
    value: float | str | None = None
    level: Literal["ok", "warn", "critical"] = "ok"


class HealthStatus(BaseModel):
    state: HealthState
    evidence: list[Evidence] = Field(default_factory=list)
    resource_id: str | None = None


class TimeRange(BaseModel):
    start: datetime
    end: datetime

    @field_validator("end")
    @classmethod
    def _ordered(cls, end: datetime, info: Any) -> datetime:
        start = info.data.get("start")
        if start is not None and end < start:
            raise ValueError("end must not be before start")
        return end


class FieldFilter(BaseModel):
    """Caller filter: a field and the scalar values it may take. Always placed under ``must``."""

    field: str
    values: list[str | int | float | bool] = Field(min_length=1, max_length=100)

    @field_validator("field")
    @classmethod
    def _safe_field(cls, field: str) -> str:
        if not _FIELD_RE.match(field):
            raise ValueError("invalid field name")
        if field.lower() == TENANT_FIELD:
            raise ValueError("the tenant field cannot be filtered by callers")
        return field


class Query(BaseModel):
    """Structured query. There is deliberately no field that carries raw Elasticsearch DSL."""

    filters: list[FieldFilter] = Field(default_factory=list, max_length=20)
    text: str | None = Field(default=None, max_length=512)
    time_range: TimeRange | None = None
    size: int = Field(default=100, ge=1, le=1000)


class MetricSeries(BaseModel):
    points: list[dict[str, Any]] = Field(default_factory=list)


class LogPage(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class TracePage(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class LineageGraph(BaseModel):
    edges: list[dict[str, Any]] = Field(default_factory=list)


class QualityReport(BaseModel):
    checks: list[dict[str, Any]] = Field(default_factory=list)


class StreamReport(BaseModel):
    streams: list[dict[str, Any]] = Field(default_factory=list)


class Incident(BaseModel):
    id: str | None = None
    title: str | None = None
    severity: str | None = None
    status: str | None = None
    resource_id: str | None = None
    opened_at: datetime | None = None


class SloCounts(BaseModel):
    """Good and total event counts for one SLO over a range, summed from tenant-verified ``slo`` documents."""
    slo_id: str
    good: int = 0
    total: int = 0
