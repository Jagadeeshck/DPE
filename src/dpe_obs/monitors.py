"""Default monitor catalog, rendered per tenant. A rendered rule without the tenant filter is rejected."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from dpe.tenancy import TenantContext
from dpe_obs.query import safe_tenant_id

CATALOG_PATH = Path(__file__).resolve().parents[2] / "monitors" / "default.yaml"
_PLACEHOLDER = "{{tenant_id}}"


def load_catalog(path: Path = CATALOG_PATH) -> list[dict[str, Any]]:
    monitors = yaml.safe_load(path.read_text(encoding="utf-8"))["monitors"]
    ids = [m["id"] for m in monitors]
    if len(ids) != len(set(ids)):
        raise ValueError("monitor ids must be unique")
    return monitors


def _substitute(node: Any, tenant: str) -> Any:
    if isinstance(node, str):
        return node.replace(_PLACEHOLDER, tenant)
    if isinstance(node, list):
        return [_substitute(v, tenant) for v in node]
    if isinstance(node, dict):
        return {k: _substitute(v, tenant) for k, v in node.items()}
    return node


def render_monitor(monitor: dict[str, Any], ctx: TenantContext) -> dict[str, Any]:
    tenant = safe_tenant_id(ctx.tenant_id)
    rendered = _substitute(monitor, tenant)
    if rendered.get("index") != f"dataobs-{tenant}-metrics-*" and not str(rendered.get("index", "")).startswith(
        f"dataobs-{tenant}-"
    ):
        raise ValueError(f"monitor {monitor.get('id')} does not target the tenant index pattern")
    if {"term": {"dpe.tenant": tenant}} not in rendered.get("filter", []):
        raise ValueError(f"monitor {monitor.get('id')} lacks the tenant filter")
    if _PLACEHOLDER in str(rendered):
        raise ValueError("unresolved tenant placeholder")
    return {**rendered, "space": f"dpe-{tenant}"}


def render_default_monitors(ctx: TenantContext, catalog: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    return [render_monitor(m, ctx) for m in (catalog if catalog is not None else load_catalog())]
