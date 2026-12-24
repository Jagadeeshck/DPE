"""Delivery and security routes: runs, DORA, findings, scanner import and the signed delivery webhook.

Reads go through the observability gateway (tenant filter from the ``TenantContext``). The webhook is unauthenticated
but signed: the tenant comes from the registration named in ``X-DPE-Registration``, never from the body.
"""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Callable
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi import Query as QueryParam
from dpe.secrets import SecretResolver
from dpe.tenancy import ActorType, Role, TenantContext
from dpe_api.dependencies import get_repository, get_secret_resolver
from dpe_api.guards import Permission, check_body_tenant, not_found, require, unauthorized
from dpe_api.obs_dependencies import IndexerUnavailable, get_clock, get_delivery_indexer, get_obs_gateway
from dpe_api.routes_obs_reads import From, To, gateway_body, time_range
from dpe_obs.delivery.dora import compute_dora
from dpe_obs.delivery.importers import MAX_BODY_BYTES as MAX_IMPORT_BYTES, FindingImportError
from dpe_obs.delivery.webhook import MAX_WEBHOOK_BYTES, DeliveryIndexer, DeliveryWebhookIngestor
from dpe_obs.models import Query
from dpe_store import StoreError
router = APIRouter(prefix="/v1")
REGISTRATION_HEADER = "x-dpe-registration"
WEBHOOK_ACTOR = "delivery-webhook"
REJECTION_WINDOW_SECONDS = 300
DORA_WINDOW = timedelta(days=30)
Ident = Annotated[str, QueryParam(min_length=1, max_length=256)]
async def read_capped(request: Request, limit: int) -> bytes:
    """Read the body, refusing with 413 as soon as it exceeds ``limit`` (before anything hashes or parses it)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="payload_too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="payload_too_large")
        chunks.append(chunk)
    return b"".join(chunks)
@router.get("/delivery/runs")
def list_delivery_runs(ctx: TenantContext = Depends(require(Permission.read)), gateway: Any = Depends(get_obs_gateway)
                       ) -> dict[str, Any]:
    result = gateway.delivery_events(ctx, Query(size=100))
    return gateway_body(result, lambda d: not d)
@router.get("/delivery/dora")
def get_dora(start: From = None, end: To = None, ctx: TenantContext = Depends(require(Permission.read)),
             gateway: Any = Depends(get_obs_gateway), clock: Callable[[], datetime] = Depends(get_clock)
             ) -> dict[str, Any]:
    window = time_range(clock, start, end, DORA_WINDOW)
    result = gateway.delivery_events(ctx, Query(time_range=window, size=1000))
    if result.data is None:  # degraded or unsupported: no metric is invented
        return {"status": "no_data", "observability_status": result.observability_status}
    body = compute_dora(result.data, window).model_dump(mode="json")
    body["observability_status"] = result.observability_status
    return body
@router.get("/security/findings")
def list_security_findings(ctx: TenantContext = Depends(require(Permission.read)),
                           gateway: Any = Depends(get_obs_gateway)) -> dict[str, Any]:
    return gateway_body(gateway.security_findings(ctx, Query(size=1000)), lambda d: not d)
@router.post("/security/findings/import")
async def import_security_findings(request: Request, project_id: Ident, environment_id: str | None = None,
                                   resource_id: str | None = None, kind: str | None = None,
                                   ctx: TenantContext = Depends(require(Permission.write)),
                                   repo=Depends(get_repository), resolver: SecretResolver = Depends(get_secret_resolver),
                                   indexer: DeliveryIndexer = Depends(get_delivery_indexer),
                                   clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    raw = await read_capped(request, MAX_IMPORT_BYTES)
    try:
        document = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="report is not valid JSON") from None
    if isinstance(document, dict) and isinstance(document.get("tenant_id"), str):
        check_body_tenant(ctx, document["tenant_id"])
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.projects.get(project_id) is None:
        raise not_found()
    if environment_id is not None and tenant_repo.environments.get(environment_id) is None:
        raise not_found()
    ingestor = DeliveryWebhookIngestor(resolver, indexer, lambda c: repo.for_tenant(c).audit, lambda c: None, clock)
    try:
        outcome = ingestor.import_findings(ctx, document, project_id, environment_id, resource_id, kind)
    except PermissionError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role") from None
    except FindingImportError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    except IndexerUnavailable:
        raise _storage_unavailable() from None
    return {"imported": outcome.imported, "format": outcome.format, "components": outcome.components}
def _storage_unavailable() -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={
        "code": "observability_unavailable", "message": "Observability storage is not available"})
class _TenantAudit:
    """Audit appender for rejected webhooks: at most one event per registration and window (an unauthenticated
    caller cannot flood the audit log), and never an error for a suspended tenant."""
    def __init__(self, tenant_repo: Any, registration_id: str, now: datetime) -> None:
        self._repo, self._key, self._now = tenant_repo, registration_id, now
    def append(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any]) -> None:
        seconds = REJECTION_WINDOW_SECONDS
        stamp = int(self._now.astimezone(timezone.utc).timestamp()) // seconds * seconds
        # One second after the window start: the incident webhook counts on the same registration at the exact start,
        # and the two must not share a budget (a rejected incident hook would hide a rejected delivery hook).
        window_start = datetime.fromtimestamp(stamp + 1, tz=timezone.utc)
        try:
            if self._repo.webhook_throttle.hit(self._key, window_start) == 1:
                self._repo.audit.append(action, resource_type, resource_id, metadata)
                self._repo.webhook_throttle.prune(window_start - timedelta(seconds=seconds * 12))
        except StoreError:
            pass
@router.post("/hooks/delivery/{source}", status_code=status.HTTP_202_ACCEPTED)
async def delivery_webhook(source: str, request: Request, repo=Depends(get_repository),
                           resolver: SecretResolver = Depends(get_secret_resolver),
                           indexer: DeliveryIndexer = Depends(get_delivery_indexer),
                           clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    body = await read_capped(request, MAX_WEBHOOK_BYTES)  # before the secret is resolved or the HMAC computed
    registration_id = request.headers.get(REGISTRATION_HEADER, "")
    registration = repo.platform.dataobs_registrations.get(registration_id) if registration_id else None
    tenant = repo.platform.tenants.get(registration.tenant_id) if registration is not None else None
    if registration is None or tenant is None:
        raise unauthorized()
    ctx = TenantContext(tenant.id, WEBHOOK_ACTOR, Role.admin, tenant.status, ActorType.system)
    tenant_repo = repo.for_tenant(ctx)
    ingestor = DeliveryWebhookIngestor(
        resolver, indexer, lambda c: _TenantAudit(tenant_repo, registration.id, clock()),
        lambda c: registration.secret_ref, clock)
    try:
        outcome = ingestor.handle(ctx, source, body, dict(request.headers))
    except IndexerUnavailable:
        raise _storage_unavailable() from None
    if outcome.accepted:
        return {"indexed": outcome.indexed}
    if outcome.status_code == 401:  # same body for every authentication failure
        raise unauthorized()
    raise HTTPException(status_code=outcome.status_code,
                        detail={"code": outcome.reason or "rejected", "message": outcome.reason or "rejected"})
