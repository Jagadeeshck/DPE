"""Repository protocols added in contract version 1.4.0 (docs/contracts/repository.md).
Same rules as ``protocol.py``: tenant-bound, cross-tenant ids look missing, one audit event per mutation.
"""
from __future__ import annotations
from datetime import datetime
from typing import Any, Protocol
from dpe_store.models import SecretRef
from dpe_store.models_ext import (
    AccessGrantRecord,
    AccessRequestRecord,
    ConnectorIntegration,
    ConnectorPluginRecord,
    DataObsRegistration,
    NotificationChannel,
    PlatformResource,
    Remediation,
)


class RemediationRepo(Protocol):
    def create(self, incident_id: str, action_id: str, environment_id: str, base_blueprint_version: int,
               summary: str, blueprint_diff: dict[str, Any], impact: str = "",
               risk: str = "medium") -> Remediation | None: ...

    def get(self, remediation_id: str) -> Remediation | None: ...

    def list(self, incident_id: str | None = None) -> list[Remediation]: ...

    def mark_selected(self, remediation_id: str, run_id: str, blueprint_id: str) -> Remediation | None: ...

    def set_outcome(self, remediation_id: str, outcome: str) -> Remediation | None: ...


class NotificationChannelRepo(Protocol):
    def create(self, kind: str, name: str, secret_ref: SecretRef, config: dict[str, Any] | None = None,
               events: list[str] | None = None) -> NotificationChannel: ...

    def get(self, channel_id: str) -> NotificationChannel | None: ...

    def list(self) -> list[NotificationChannel]: ...

    def delete(self, channel_id: str) -> bool: ...


class DataObsRegistrationRepo(Protocol):
    def set(self, secret_ref: SecretRef) -> DataObsRegistration: ...

    def get(self) -> DataObsRegistration | None: ...


class PlatformDataObsRegistrationRepo(Protocol):
    """Platform-level lookup used by the webhook to find the tenant from a registration id."""

    def get(self, registration_id: str) -> DataObsRegistration | None: ...


class ConnectorIntegrationRepo(Protocol):
    def put(self, platform_id: str, admin_ref: SecretRef, config: dict[str, Any] | None = None
            ) -> ConnectorIntegration: ...

    def get(self, platform_id: str) -> ConnectorIntegration | None: ...

    def list(self) -> list[ConnectorIntegration]: ...


class AccessRequestRepo(Protocol):
    def create(self, platform_id: str, access_mode: str, scope: dict[str, Any], justification: str, duration: str,
               principal: str | None = None) -> AccessRequestRecord: ...

    def get(self, request_id: str) -> AccessRequestRecord | None: ...

    def list(self, state: str | None = None) -> list[AccessRequestRecord]: ...

    def set_state(self, request_id: str, state: str, *, reason: str | None = None,
                  decided_at: datetime | None = None, grant_id: str | None = None,
                  policy_results: list[dict[str, Any]] | None = None,
                  plan_preview: dict[str, Any] | None = None) -> AccessRequestRecord | None: ...

    def add_approval(self, request_id: str, kind: str, decision: str, comment: str = ""
                     ) -> AccessRequestRecord | None: ...


class AccessGrantRepo(Protocol):
    def create(self, request_id: str, platform_id: str, granted_mode: str, granted_scope: dict[str, Any],
               role_name: str, principal: str | None, statements: list[str], expires_at: datetime,
               next_review_at: datetime | None = None, resource_id: str | None = None
               ) -> AccessGrantRecord | None: ...

    def get(self, grant_id: str) -> AccessGrantRecord | None: ...

    def get_by_request(self, request_id: str) -> AccessGrantRecord | None: ...

    def list(self, state: str | None = None) -> list[AccessGrantRecord]: ...

    def set_state(self, grant_id: str, state: str, **fields: Any) -> AccessGrantRecord | None: ...


class PlatformResourceRepo(Protocol):
    def register(self, component_type: str, provider_id: str, external_id: str, name: str,
                 environment_id: str | None = None) -> PlatformResource: ...

    def get(self, resource_id: str) -> PlatformResource | None: ...

    def list(self, component_type: str | None = None) -> list[PlatformResource]: ...

    def retire(self, resource_id: str) -> PlatformResource | None: ...


class ConnectorPluginRepo(Protocol):
    def record(self, plugin_id: str, platform_id: str, version: str, manifest: dict[str, Any],
               signature_valid: bool) -> ConnectorPluginRecord: ...

    def get(self, record_id: str) -> ConnectorPluginRecord | None: ...

    def list(self) -> list[ConnectorPluginRecord]: ...
