"""Signed DataObs incident intake and the registration route.

The tenant comes from the registration found by ``X-DPE-Registration``, never from the body. The HMAC key is a
SecretRef scoped to that tenant, resolved here for this request only. Unknown registration, unresolvable secret and
bad signature give the same 401 body.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import ActorType, Role, TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_secret_resolver
from dpe_api.guards import Permission, check_body_tenant, check_secret_ref, require, unauthorized
from dpe_api.incidents.bodies import incident_body
from dpe_api.incidents.dependencies import get_clock
from dpe_api.incidents.notify import NotificationService, get_notification_service
from dpe_api.incidents.signature import verify
from dpe_store import StoreError
from dpe_store.models import SecretRef

router = APIRouter(prefix="/v1")

MAX_BODY_BYTES = 256 * 1024
REGISTRATION_HEADER = "x-dpe-registration"
SIGNATURE_HEADER = "x-dpe-signature"
WEBHOOK_ACTOR = "dataobs-webhook"
INVALID_SIGNATURE_WINDOW_SECONDS = 300


class DataObsRegistrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret_ref: SecretRef
    tenant_id: str | None = None


class WebhookIncident(BaseModel):
    model_config = ConfigDict(extra="ignore")
    incident_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=500)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    resource_id: str | None = Field(default=None, max_length=512)
    environment_id: str | None = Field(default=None, max_length=128)
    tenant_id: str | None = None


@router.put("/integrations/dataobs")
def put_registration(payload: DataObsRegistrationInput, ctx: TenantContext = Depends(require(Permission.admin)),
                     repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.secret_ref.scope != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    check_secret_ref(ctx, payload.secret_ref)
    registration = repo.for_tenant(ctx).dataobs_registrations.set(payload.secret_ref)
    return {"registration_id": registration.id, "secret_ref": payload.secret_ref.model_dump(),
            "updated_at": registration.updated_at.isoformat()}


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="payload_too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="payload_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _audit_invalid_signature(tenant_repo: Any, registration_id: str, now: datetime) -> None:
    """At most one audit event per registration and window: the counter lives in the store, so it holds across
    processes. A suspended tenant cannot be written to; the 401 still goes out."""
    seconds = INVALID_SIGNATURE_WINDOW_SECONDS
    stamp = int(now.astimezone(timezone.utc).timestamp()) // seconds * seconds
    window_start = datetime.fromtimestamp(stamp, tz=timezone.utc)
    try:
        count = tenant_repo.webhook_throttle.hit(registration_id, window_start)
        if count == 1:
            tenant_repo.audit.append("security.webhook_signature_invalid", "dataobs_registration", registration_id, {})
            tenant_repo.webhook_throttle.prune(window_start - timedelta(seconds=seconds * 12))
    except StoreError:
        pass


@router.post("/hooks/dataobs/incidents", status_code=status.HTTP_202_ACCEPTED)
async def dataobs_incident_webhook(request: Request, repo=Depends(get_repository),
                                   resolver: SecretResolver = Depends(get_secret_resolver),
                                   redactor: Redactor = Depends(get_redactor),
                                   notifier: NotificationService = Depends(get_notification_service),
                                   clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    body = await _read_body(request)
    registration_id = request.headers.get(REGISTRATION_HEADER, "")
    registration = repo.platform.dataobs_registrations.get(registration_id) if registration_id else None
    tenant = repo.platform.tenants.get(registration.tenant_id) if registration is not None else None
    if registration is None or tenant is None:
        raise unauthorized()
    ctx = TenantContext(tenant.id, WEBHOOK_ACTOR, Role.admin, tenant.status, ActorType.system)
    try:
        key = resolver.resolve(registration.secret_ref, tenant.id).reveal().encode()
    except Exception:  # noqa: BLE001 - same response as a bad signature
        raise unauthorized() from None
    tenant_repo = repo.for_tenant(ctx)
    if not verify(key, body, request.headers.get(SIGNATURE_HEADER)):
        _audit_invalid_signature(tenant_repo, registration.id, clock())
        raise unauthorized()
    try:
        event = WebhookIncident.model_validate_json(body)
    except ValidationError as exc:
        errors = [{"loc": e.get("loc"), "type": e.get("type")} for e in exc.errors()]
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=errors) from None
    check_body_tenant(ctx, event.tenant_id)
    environment_id = None
    if event.environment_id and tenant_repo.environments.get(event.environment_id) is not None:
        environment_id = event.environment_id
    incident, created = tenant_repo.incidents.create_or_get(
        event.severity, redactor.redact_text(event.title), event.resource_id, event.incident_id, environment_id)
    if not created:
        return incident_body(incident, redactor)
    notifier.notify(ctx, "incident.opened", {"incident_id": incident.id, "severity": incident.severity,
                                             "title": incident.title})
    return incident_body(incident, redactor)
