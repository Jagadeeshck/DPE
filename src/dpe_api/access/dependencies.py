"""Dependencies of the access routes. Tests and deployment override these through ``dependency_overrides``."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Mapping

from fastapi import Depends

from dpe.secrets import Redactor, SecretResolver
from dpe_api.access.connectors import ConnectorProvider, default_provider
from dpe_api.access.policy import DenyExternalWrite, ExternalWritePolicy
from dpe_api.access.service import AccessService
from dpe_api.dependencies import get_redactor, get_repository, get_secret_resolver
from dpe_api.incidents.dependencies import get_clock
from dpe_api.incidents.notify import NotificationService, get_notification_service

_provider = default_provider()
_deny_external_write = DenyExternalWrite()


def get_connector_provider() -> ConnectorProvider:
    return _provider


def get_external_write_policy() -> ExternalWritePolicy:
    """Default deny. The governance profile (``allow_external_write``) replaces it when that workflow lands."""
    return _deny_external_write


def get_plugin_trusted_keys() -> Mapping[str, bytes]:
    """Key id to raw Ed25519 public key. None are trusted by default, so every plugin install is rejected."""
    return {}


def get_access_service(repo: Any = Depends(get_repository),
                       provider: ConnectorProvider = Depends(get_connector_provider),
                       resolver: SecretResolver = Depends(get_secret_resolver),
                       redactor: Redactor = Depends(get_redactor),
                       write_policy: ExternalWritePolicy = Depends(get_external_write_policy),
                       notifier: NotificationService = Depends(get_notification_service),
                       clock: Callable[[], datetime] = Depends(get_clock)) -> AccessService:
    return AccessService(repo, provider, resolver, redactor, write_policy, notifier, clock)
