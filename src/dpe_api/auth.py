from __future__ import annotations


from fastapi import Depends, Header, HTTPException, status
from pydantic import BaseModel

from dpe.tenancy import Role
from dpe_api.authn import AuthenticationError, LegacyConfigError, LegacyEnvAuthenticator


class AuthenticatedUser(BaseModel):
    username: str
    role: Role


def get_current_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    try:
        ctx = LegacyEnvAuthenticator().authenticate(authorization)
    except LegacyConfigError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    except AuthenticationError:
        detail = "Missing bearer token" if not authorization else "Invalid bearer token"
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail) from None
    return AuthenticatedUser(username=ctx.user_id, role=ctx.role)


def require_role(*allowed_roles: Role):
    def _role_guard(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user

    return _role_guard
