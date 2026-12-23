"""Notification channels and the NotificationService. A channel holds a SecretRef plus non-secret config.

The reference is resolved inside the send, the message is scrubbed with the Redactor, and a failed send is audited
as ``notification.failed`` without failing the request.
"""
from __future__ import annotations

import logging
from typing import Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from dpe.secrets import Redactor, SecretResolver, SecretValue
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_secret_resolver
from dpe_api.guards import Permission, check_body_tenant, check_secret_ref, not_found, require
from dpe_api.routes_deployments import _plaintext_secret_paths
from dpe_store import StoreError
from dpe_store.models import SecretRef
from dpe_store.models_ext import NotificationChannel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1")

NOTIFICATION_EVENTS = ("incident.opened", "access_request.rejected", "access_review.due")


class NotificationSender(Protocol):
    """Delivers one message. ``secret`` is the resolved channel secret (for example a webhook URL or token)."""

    def send(self, channel: NotificationChannel, secret: SecretValue, message: dict[str, Any]) -> None: ...


class NoopSender:
    """Default sender: logs that a notification would go out, never the target or the message."""

    def send(self, channel: NotificationChannel, secret: SecretValue, message: dict[str, Any]) -> None:
        logger.info("notification for channel %s (%s) not delivered: no sender is configured", channel.id, channel.kind)


_default_sender = NoopSender()


def get_notification_sender() -> NotificationSender:
    return _default_sender


class NotificationService:
    def __init__(self, repository: Any, resolver: SecretResolver, redactor: Redactor,
                 sender: NotificationSender) -> None:
        self.repository = repository
        self.resolver = resolver
        self.redactor = redactor
        self.sender = sender

    def notify(self, ctx: TenantContext, event: str, payload: dict[str, Any]) -> int:
        """Send ``event`` to every channel of the tenant that subscribes to it. Returns the number delivered."""
        tenant_repo = self.repository.for_tenant(ctx)
        delivered = 0
        for channel in tenant_repo.notification_channels.list():
            if channel.events and event not in channel.events:
                continue
            try:
                secret = self.resolver.resolve(channel.secret_ref, ctx.tenant_id)
                scrubbed = self.redactor.fork([secret]).scrub({"event": event, **payload})
                self.sender.send(channel, secret, scrubbed)
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - a notification must never fail the request
                self._audit_failure(tenant_repo, channel, event, exc)
        return delivered

    @staticmethod
    def _audit_failure(tenant_repo: Any, channel: NotificationChannel, event: str, exc: Exception) -> None:
        try:
            tenant_repo.audit.append("notification.failed", "notification_channel", channel.id,
                                     {"event": event, "reason": type(exc).__name__})
        except StoreError:
            logger.warning("notification failure for channel %s could not be audited", channel.id)


def get_notification_service(repo: Any = Depends(get_repository),
                             resolver: SecretResolver = Depends(get_secret_resolver),
                             redactor: Redactor = Depends(get_redactor),
                             sender: NotificationSender = Depends(get_notification_sender)) -> NotificationService:
    return NotificationService(repo, resolver, redactor, sender)


class ChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["webhook", "slack", "email", "pagerduty"]
    name: str = Field(min_length=1, max_length=200)
    secret_ref: SecretRef
    config: dict[str, Any] = Field(default_factory=dict)
    events: list[Literal["incident.opened", "access_request.rejected", "access_review.due"]] = Field(
        default_factory=list)
    tenant_id: str | None = None


@router.get("/notification-channels")
def list_channels(ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository)):
    return [c.model_dump(mode="json") for c in repo.for_tenant(ctx).notification_channels.list()]


@router.post("/notification-channels", status_code=status.HTTP_201_CREATED)
def create_channel(payload: ChannelCreate, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.secret_ref.scope != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    check_secret_ref(ctx, payload.secret_ref)
    if _plaintext_secret_paths(payload.config):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "PLAINTEXT_SECRET",
                                    "message": "Use the secret_ref instead of a plaintext secret value in config"})
    channel = repo.for_tenant(ctx).notification_channels.create(
        payload.kind, payload.name, payload.secret_ref, payload.config, list(payload.events))
    return channel.model_dump(mode="json")


@router.delete("/notification-channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(channel_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo=Depends(get_repository)) -> Response:
    if not repo.for_tenant(ctx).notification_channels.delete(channel_id):
        raise not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
