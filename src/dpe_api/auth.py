from __future__ import annotations

import json
import os
from enum import Enum

from fastapi import Depends, Header, HTTPException, status
from pydantic import BaseModel, ValidationError


class Role(str, Enum):
    viewer = "viewer"
    builder = "builder"
    approver = "approver"
    admin = "admin"


class AuthenticatedUser(BaseModel):
    username: str
    role: Role


class _TokenUser(BaseModel):
    username: str
    role: Role


def _unauthenticated_dev_enabled() -> bool:
    return os.getenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", "false").lower() == "true"


def _token_map() -> dict[str, AuthenticatedUser]:
    users: dict[str, AuthenticatedUser] = {}
    single_token = os.getenv("DPE_API_TOKEN")
    if single_token:
        users[single_token] = AuthenticatedUser(username="local-admin", role=Role.admin)

    users_json = os.getenv("DPE_API_USERS")
    if users_json:
        try:
            parsed = json.loads(users_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Invalid DPE_API_USERS configuration") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Invalid DPE_API_USERS configuration")
        for token, user_data in parsed.items():
            try:
                user = _TokenUser.model_validate(user_data)
            except ValidationError as exc:
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Invalid DPE_API_USERS configuration") from exc
            users[token] = AuthenticatedUser(username=user.username, role=user.role)
    return users


def get_current_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    if not authorization:
        if _unauthenticated_dev_enabled():
            return AuthenticatedUser(username="dev-user", role=Role.admin)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")

    users = _token_map()
    user = users.get(token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    return user


def require_role(*allowed_roles: Role):
    def _role_guard(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user

    return _role_guard
