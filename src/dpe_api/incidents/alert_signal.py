"""Kibana alert signal: "signal, then verify by pull" for the Elasticsearch observability backend.

The Kibana webhook connector sends only ``{"rule_id": ...}`` with ``X-DPE-Registration`` and ``X-DPE-Token`` (the
secret behind ``dpe_obs.signal_token.signal_token_ref``, a per-tenant secret that is not the DataObs HMAC registration
secret). The registration id only finds the tenant. Nothing in the
body is trusted beyond the rule id, which must carry the tenant prefix: on a valid signal DPE pulls that rule's alerts
through the tenant-scoped ``AlertSource`` and creates incidents from what it reads. A replayed or forged signal can
at most cause a harmless re-check. ``sync_alerts`` is also what the scheduled catch-up poll runs.
"""
from __future__ import annotations
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import ActorType, Role, TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_secret_resolver
from dpe_api.guards import unauthorized
from dpe_api.incidents.clearance import (
    NoCompletedRemediationError, ObservationSource, evaluate_clearance, window_seconds,
)
from dpe_api.incidents.dependencies import get_clock, get_observation_source
from dpe_api.incidents.notify import NotificationService, get_notification_service
from dpe_api.incidents.webhook import (
    INVALID_SIGNATURE_WINDOW_SECONDS, REGISTRATION_HEADER, _audit_invalid_signature, _read_body,
)
from dpe_obs.alerts import DegradedAlertSource, KibanaAlert, alert_source_from_environment, valid_rule_id
from dpe_obs.models import GatewayResult
from dpe_obs.signal_token import signal_token_ref
from dpe_store import StoreError
from dpe_store.models import IncidentState
logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1")
TOKEN_HEADER = "x-dpe-token"
SIGNAL_ACTOR = "kibana-alert-signal"
SOURCE_PREFIX = "kibana:"
RECOVERED_ACTION = "incident.alert_recovered"
LOOKBACK = timedelta(hours=24)
MAX_SIGNALS_PER_WINDOW = 120
# Valid signals are counted in the webhook throttle table under a window start offset by one second, so they never
# share a counter with the invalid-signature windows (which start on multiples of the window length).
SIGNAL_WINDOW_OFFSET = timedelta(seconds=1)
class AlertSource(Protocol):
    def alerts(self, ctx: TenantContext, rule_id: str | None, since: datetime) -> GatewayResult[list[KibanaAlert]]:
        ...
_default_source = DegradedAlertSource()
_environment_source: dict[str, AlertSource | None] = {}
def get_alert_source() -> AlertSource:
    """A ``KibanaAlertSource`` on the Elasticsearch named by ``DPE_ELASTICSEARCH_URL`` when the backend is
    ``elasticsearch``; otherwise the degraded source, which never invents alerts. Tests override this dependency."""
    if "source" not in _environment_source:
        _environment_source["source"] = alert_source_from_environment()
    return _environment_source["source"] or _default_source
class AlertSignal(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rule_id: str = Field(min_length=1, max_length=128)
@dataclass
class SyncResult:
    status: str
    opened: int = 0
    recovered: int = 0
def sync_alerts(ctx: TenantContext, tenant_repo: Any, alerts: list[KibanaAlert], redactor: Redactor,
                notifier: NotificationService | None, observation: ObservationSource | None, now: datetime,
                window: int) -> tuple[int, int]:
    """Create one incident per active alert (``source_ref`` ``kibana:<alert uuid>``, idempotent through the unique
    index) and mark recovered alerts on their incident once (audit ``incident.alert_recovered``), then run the
    clearance check for it. Returns (opened, recovered)."""
    opened = recovered = 0
    for alert in alerts:
        source_ref = SOURCE_PREFIX + alert.uuid
        if alert.status == "active":
            environment_id = None
            if alert.environment_id and tenant_repo.environments.get(alert.environment_id) is not None:
                environment_id = alert.environment_id
            incident, created = tenant_repo.incidents.create_or_get(
                alert.severity, redactor.redact_text(alert.title), alert.resource_id, source_ref, environment_id)
            if created:
                opened += 1
                if notifier is not None:
                    notifier.notify(ctx, "incident.opened", {"incident_id": incident.id,
                                                             "severity": incident.severity, "title": incident.title})
            continue
        incident = tenant_repo.incidents.get_by_source_ref(source_ref)
        if incident is None or incident.state == IncidentState.cleared:
            continue
        if any(e.action == RECOVERED_ACTION for e in tenant_repo.audit.list("incident", incident.id)):
            continue
        tenant_repo.audit.append(RECOVERED_ACTION, "incident", incident.id, {"source_ref": source_ref})
        recovered += 1
        if observation is not None:
            try:
                evaluate_clearance(ctx, tenant_repo, incident, observation, now, window)
            except NoCompletedRemediationError:
                pass
    return opened, recovered
def pull_and_sync(ctx: TenantContext, repo: Any, source: AlertSource, rule_id: str | None, redactor: Redactor,
                  notifier: NotificationService | None, observation: ObservationSource | None,
                  now: datetime) -> SyncResult:
    """Read the tenant's alerts (one rule, or all of the tenant's rules for the catch-up poll) and sync them."""
    result = source.alerts(ctx, rule_id, now - LOOKBACK)
    if result.observability_status != "ok" or result.data is None:
        return SyncResult(status=result.observability_status)
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    window = window_seconds(tenant.settings if tenant is not None else {})
    opened, recovered = sync_alerts(ctx, repo.for_tenant(ctx), result.data, redactor, notifier, observation, now,
                                    window)
    return SyncResult(status="ok", opened=opened, recovered=recovered)
def _signal_allowed(tenant_repo: Any, registration_id: str, now: datetime) -> bool:
    seconds = INVALID_SIGNATURE_WINDOW_SECONDS
    stamp = int(now.astimezone(timezone.utc).timestamp()) // seconds * seconds
    window_start = datetime.fromtimestamp(stamp, tz=timezone.utc) + SIGNAL_WINDOW_OFFSET
    try:
        count = tenant_repo.webhook_throttle.hit(registration_id, window_start)
    except StoreError:
        return True
    return count is None or count <= MAX_SIGNALS_PER_WINDOW
@router.post("/hooks/kibana/alerts", status_code=status.HTTP_202_ACCEPTED)
async def kibana_alert_signal(request: Request, repo=Depends(get_repository),
                              resolver: SecretResolver = Depends(get_secret_resolver),
                              redactor: Redactor = Depends(get_redactor),
                              notifier: NotificationService = Depends(get_notification_service),
                              observation: ObservationSource = Depends(get_observation_source),
                              source: AlertSource = Depends(get_alert_source),
                              clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    body = await _read_body(request)
    registration_id = request.headers.get(REGISTRATION_HEADER, "")
    registration = repo.platform.dataobs_registrations.get(registration_id) if registration_id else None
    tenant = repo.platform.tenants.get(registration.tenant_id) if registration is not None else None
    if registration is None or tenant is None:
        raise unauthorized()
    ctx = TenantContext(tenant.id, SIGNAL_ACTOR, Role.admin, tenant.status, ActorType.system)
    try:
        expected = resolver.resolve(signal_token_ref(tenant.id), tenant.id).reveal().encode()
    except Exception:  # noqa: BLE001 - same response as a bad token
        raise unauthorized() from None
    tenant_repo = repo.for_tenant(ctx)
    presented = request.headers.get(TOKEN_HEADER, "").encode()
    now = clock()
    if not expected or not hmac.compare_digest(expected, presented):
        _audit_invalid_signature(tenant_repo, registration.id, now)
        raise unauthorized()
    if ctx.is_suspended:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_suspended")
    try:
        signal = AlertSignal.model_validate_json(body)
    except ValidationError as exc:
        errors = [{"loc": e.get("loc"), "type": e.get("type")} for e in exc.errors()]
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=errors) from None
    if not valid_rule_id(ctx, signal.rule_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unknown_rule")
    if not _signal_allowed(tenant_repo, registration.id, now):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate_limited")
    result = pull_and_sync(ctx, repo, source, signal.rule_id, redactor, notifier, observation, now)
    return {"status": result.status, "opened": result.opened, "recovered": result.recovered}
