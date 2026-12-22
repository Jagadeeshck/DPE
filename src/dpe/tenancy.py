"""Tenant identity shared by every DPE layer (docs/contracts/tenancy.md).

This module lives in the base ``dpe`` package so that the store, worker, providers and API can all import it
without importing each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

DEFAULT_TENANT_ID = "00000000-0000-4000-8000-000000000001"


class Role(str, Enum):
    viewer = "viewer"
    builder = "builder"
    approver = "approver"
    admin = "admin"


class TenantStatus(str, Enum):
    active = "active"
    suspended = "suspended"


class ActorType(str, Enum):
    user = "user"
    agent = "agent"
    system = "system"


@dataclass(frozen=True)
class TenantContext:
    """Identity of the caller. Built only by an authenticator from a verified credential."""

    tenant_id: str
    user_id: str
    role: Role
    tenant_status: TenantStatus = TenantStatus.active
    actor_type: ActorType = ActorType.user

    @property
    def is_suspended(self) -> bool:
        return self.tenant_status == TenantStatus.suspended
