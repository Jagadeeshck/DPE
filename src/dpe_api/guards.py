"""Request guards: tenant context, permission checks and tenant-safe error responses."""
from __future__ import annotations

from enum import Enum
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, status

from dpe.secrets import AWS_TENANT_PREFIX, name_in_tenant_namespace
from dpe.telemetry import set_tenant as set_telemetry_tenant
from dpe.tenancy import Role, TenantContext
from dpe_api.authn import AuthenticationError, Authenticator, MfaRequiredError
from dpe_api.dependencies import get_authenticator, get_repository


class Permission(str, Enum):
    read = "read"
    write = "write"
    approve = "approve"
    admin = "admin"


_ALL = frozenset(Role)
PERMISSIONS: dict[Permission, frozenset[Role]] = {
    Permission.read: _ALL,
    Permission.write: frozenset({Role.builder, Role.approver, Role.admin}),
    Permission.approve: frozenset({Role.approver, Role.admin}),
    Permission.admin: frozenset({Role.admin}),
}
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
NOT_FOUND_BODY = {"code": "not_found", "message": "Resource not found"}
UNAUTHORIZED_BODY = {"code": "unauthorized", "message": "Invalid or missing credential"}


def permissions_for(role: Role) -> list[str]:
    return [p.value for p, roles in PERMISSIONS.items() if role in roles]


def not_found() -> HTTPException:
    """One fixed body for a missing resource and for a resource of another tenant."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_BODY)


def unauthorized() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHORIZED_BODY,
                         headers={"WWW-Authenticate": "Bearer"})


MFA_REQUIRED_BODY = {"code": "mfa_required", "message": "Multi-factor authentication is required"}


def mfa_required() -> HTTPException:
    """401 for a valid identity whose role needs MFA and whose session has not passed it: the console sends the
    user to the MFA step."""
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=MFA_REQUIRED_BODY,
                         headers={"WWW-Authenticate": "Bearer"})


def tenant_ctx(request: Request, authorization: str | None = Header(default=None),
               authenticator: Authenticator = Depends(get_authenticator)) -> TenantContext:
    """The only source of tenant identity for /v1 routes."""
    try:
        ctx = authenticator.authenticate(authorization)
    except MfaRequiredError:
        raise mfa_required() from None
    except AuthenticationError:
        raise unauthorized() from None
    set_telemetry_tenant(ctx.tenant_id)
    query_tenant = request.query_params.get("tenant_id")
    if query_tenant is not None and query_tenant != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    if ctx.is_suspended and request.method not in SAFE_METHODS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_suspended")
    return ctx


def require(permission: Permission):
    def _guard(ctx: TenantContext = Depends(tenant_ctx)) -> TenantContext:
        if ctx.role not in PERMISSIONS[permission]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role")
        return ctx

    return _guard


def check_body_tenant(ctx: TenantContext, payload_tenant_id: str | None) -> None:
    if payload_tenant_id is not None and payload_tenant_id != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")


def check_secret_ref(ctx: TenantContext, ref: Any) -> None:
    """422 when an ``aws-secretsmanager`` reference does not name a secret under ``dpe/tenants/<tenant>/``, or when a
    tenant names the ``local-file`` backend, which holds only the sign-in secrets DPE writes itself."""
    if ref.backend == "local-file":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "secret_backend_not_allowed", "code": "secret_backend_not_allowed",
                                    "message": "This secret backend is reserved for DPE sign-in secrets"})
    if ref.backend == "aws-secretsmanager" and not name_in_tenant_namespace(ref.name, AWS_TENANT_PREFIX, ctx.tenant_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "secret_name_not_in_tenant_namespace",
                                    "code": "secret_name_not_in_tenant_namespace",
                                    "message": "The secret name must start with dpe/tenants/<your tenant id>/"})


def separation_of_duties_ok(repo: Any, ctx: TenantContext, requested_by: str) -> bool:
    """False when the tenant enforces separation of duties and the caller requested the run."""
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    enforced = bool(tenant is not None and tenant.settings.get("separation_of_duties"))
    return not (enforced and ctx.user_id == requested_by)


__all__ = [
    "PERMISSIONS",
    "Permission",
    "check_body_tenant",
    "get_repository",
    "not_found",
    "permissions_for",
    "require",
    "separation_of_duties_ok",
    "tenant_ctx",
    "unauthorized",
]
