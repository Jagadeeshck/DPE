"""Dependencies of the observability read, delivery and security routes. Tests override these through
``app.dependency_overrides``."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Callable
from fastapi import Depends
from dpe_api.routes_observability import get_version_status
from dpe_obs.delivery.webhook import DeliveryIndexer
from dpe_obs.es_http import build_clients
from dpe_obs.gateway import CircuitBreaker, ElasticsearchGateway
from dpe_obs.models import GatewayResult
from dpe_obs.version import VersionStatus
class IndexerUnavailable(RuntimeError):
    """Observability storage is not configured, so a document cannot be written."""
class DegradedGateway:
    """Used when Elasticsearch is not configured: every read reports ``degraded``, never invented data."""
    def _degraded(self, *args: Any, **kwargs: Any) -> GatewayResult[Any]:
        return GatewayResult(data=None, observability_status="degraded")
    health = metrics = logs = traces = lineage = quality = streams = incidents = _degraded
    delivery_events = security_findings = slo_counts = _degraded
class DegradedIndexer:
    def index(self, index: str, document: dict[str, Any], doc_id: str) -> None:
        raise IndexerUnavailable("observability storage is not configured")
_breaker = CircuitBreaker()  # shared so repeated failures open it across requests
def get_obs_gateway(versions: VersionStatus = Depends(get_version_status)) -> Any:
    clients = build_clients()
    if clients is None:
        return DegradedGateway()
    return ElasticsearchGateway(client=clients[0], version_status=lambda: versions, breaker=_breaker)
def get_delivery_indexer() -> DeliveryIndexer:
    clients = build_clients()
    return clients[0] if clients is not None else DegradedIndexer()
def get_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(timezone.utc)
