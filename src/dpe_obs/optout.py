"""Observability is on by default. Opting a project out is an audited action (requirement 9.2)."""
from __future__ import annotations

from typing import Any

from dpe.tenancy import Role, TenantContext

_ALLOWED = (Role.builder, Role.approver, Role.admin)


def opt_out_of_observability(ctx: TenantContext, audit: Any, project_id: str, reason: str) -> dict[str, Any]:
    """Append the audit event and return the new project setting. ``audit`` is ``repo.audit`` from ``for_tenant(ctx)``.

    The caller persists the returned setting. The event is written first so an opt-out is never silent.
    """
    if ctx.is_suspended:
        raise PermissionError("suspended tenants are read-only")
    if ctx.role not in _ALLOWED:
        raise PermissionError("role cannot change observability settings")
    if not reason or not reason.strip():
        raise ValueError("a reason is required")
    audit.append("observability.opt_out", "project", project_id, {"reason": reason.strip()[:500]})
    return {"project_id": project_id, "observability_enabled": False}
