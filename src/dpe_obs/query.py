"""Tenant-scoped Elasticsearch query builder.

The tenant term filter and the index pattern are derived only from the ``TenantContext``. Caller input is
structured (``Query``) and is placed under ``must``. No raw query dictionary is accepted anywhere.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from dpe.tenancy import TenantContext
from dpe_obs.models import TENANT_FIELD, Query

_TENANT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
KINDS = ("metrics", "logs", "traces", "lineage", "quality", "streams", "incidents", "delivery", "security",
         "alerts", "anomalies", "slo")
WRITE_KINDS = ("delivery", "security", "alerts", "anomalies", "slo")


class InvalidTenantId(ValueError):
    """The tenant id cannot be used safely in an index name."""


def safe_tenant_id(tenant_id: str) -> str:
    if not isinstance(tenant_id, str) or not _TENANT_ID_RE.match(tenant_id):
        raise InvalidTenantId("tenant id is not valid for an index pattern")
    return tenant_id


def index_pattern(ctx: TenantContext, kind: str | None = None) -> str:
    tenant = safe_tenant_id(ctx.tenant_id)
    if kind is None:
        return f"dataobs-{tenant}-*"
    if kind not in KINDS:
        raise ValueError("unknown data kind")
    return f"dataobs-{tenant}-{kind}-*"


def write_index(ctx: TenantContext, kind: str, when: datetime) -> str:
    """Monthly index that ``dpe_obs`` writes to: ``dataobs-{tenant}-{kind}-{YYYY.MM}``. Read patterns match it."""
    tenant = safe_tenant_id(ctx.tenant_id)
    if kind not in WRITE_KINDS:
        raise ValueError("unknown data kind")
    return f"dataobs-{tenant}-{kind}-{when.year:04d}.{when.month:02d}"


def kibana_space_id(ctx: TenantContext) -> str:
    return f"dpe-{safe_tenant_id(ctx.tenant_id)}"


def tenant_filter(ctx: TenantContext) -> dict[str, Any]:
    return {"term": {TENANT_FIELD: safe_tenant_id(ctx.tenant_id)}}


def build_search(ctx: TenantContext, kind: str, query: Query | None = None, sort_desc: bool = True) -> dict[str, Any]:
    """Return ``{"index": ..., "body": ...}`` for one tenant. The tenant filter is fixed and always present."""
    query = query or Query()
    must: list[dict[str, Any]] = [{"terms": {f.field: list(f.values)}} for f in query.filters]
    if query.text:
        must.append({"match_phrase": {"message": query.text}})
    if query.time_range is not None:
        window = {"gte": query.time_range.start.isoformat(), "lte": query.time_range.end.isoformat()}
        must.append({"range": {"@timestamp": window}})
    body = {
        "size": query.size,
        "track_total_hits": False,
        "sort": [{"@timestamp": {"order": "desc" if sort_desc else "asc", "unmapped_type": "date"}}],
        "query": {"bool": {"filter": [tenant_filter(ctx)], "must": must}},
    }
    return {"index": index_pattern(ctx, kind), "body": body}
