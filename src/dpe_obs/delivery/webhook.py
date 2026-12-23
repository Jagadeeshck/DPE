"""Signed delivery webhook ingestion and scanner report import (requirements 19.3, 19.6, 19.12).

Entry points are plain Python so the route owner (WS1) can wrap them. The caller passes a ``TenantContext`` built
from the webhook registration. The tenant is never read from the body, a header or the path.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Protocol

from dpe.secrets import SecretBackendUnavailable, SecretRefLike, SecretResolver, SecretScopeError
from dpe.tenancy import Role, TenantContext
from dpe_obs.delivery.importers import import_findings
from dpe_obs.delivery.models import environment_type_for
from dpe_obs.delivery.normalizers import NORMALIZERS, NormalizeError
from dpe_obs.query import write_index

SIGNATURE_HEADERS = ("x-dpe-signature", "x-hub-signature-256")
PROJECT_HEADER = "x-dpe-project"
ENVIRONMENT_HEADER = "x-dpe-environment"
MAX_WEBHOOK_BYTES = 1_000_000
_IMPORT_ROLES = (Role.builder, Role.approver, Role.admin)


class DeliveryIndexer(Protocol):
    def index(self, index: str, document: dict[str, Any], doc_id: str) -> None: ...


class AuditAppender(Protocol):
    """``repo.audit`` from ``for_tenant(ctx)`` satisfies this."""
    def append(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class WebhookOutcome:
    status_code: int
    accepted: bool
    indexed: int = 0
    reason: str | None = None


@dataclass(frozen=True)
class ImportOutcome:
    format: str
    imported: int
    components: int


def sign_body(key: str | bytes, body: bytes) -> str:
    """The signature a sender must put in ``X-DPE-Signature``: ``sha256=<lowercase hex HMAC-SHA256 of the body>``."""
    raw_key = key.encode("utf-8") if isinstance(key, str) else key
    return "sha256=" + hmac.new(raw_key, body, hashlib.sha256).hexdigest()


def verify_signature(key: str | bytes, body: bytes, signature: str | None) -> bool:
    """True only when ``signature`` equals the expected string exactly (no case folding, no trimming)."""
    if not signature or not key:
        return False
    return hmac.compare_digest(sign_body(key, body).encode("utf-8"), signature.encode("utf-8"))


class DeliveryWebhookIngestor:
    def __init__(self, resolver: SecretResolver, indexer: DeliveryIndexer,
                 audit_for: Callable[[TenantContext], AuditAppender],
                 secret_ref_for: Callable[[TenantContext], SecretRefLike | None],
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._resolver = resolver
        self._indexer = indexer
        self._audit_for = audit_for
        self._secret_ref_for = secret_ref_for
        self._clock = clock

    def _reject(self, ctx: TenantContext, source: str, reason: str) -> WebhookOutcome:
        # Metadata is the source and a reason code only: no body, signature or secret.
        self._audit_for(ctx).append("security.webhook.rejected", "webhook", source,
                                    {"source": source, "reason": reason})
        return WebhookOutcome(status_code=401, accepted=False, reason=reason)

    def _key(self, ctx: TenantContext) -> tuple[str | None, str | None]:
        ref = self._secret_ref_for(ctx)
        if ref is None:
            return None, "no_secret_configured"
        try:
            key = self._resolver.resolve(ref, ctx.tenant_id).reveal()
        except SecretScopeError:
            return None, "secret_scope_mismatch"
        except SecretBackendUnavailable:
            return None, "secret_unavailable"
        return (key, None) if key else (None, "secret_unavailable")

    def handle(self, ctx: TenantContext, source: str, body: bytes, headers: Mapping[str, str]) -> WebhookOutcome:
        normalizer = NORMALIZERS.get(source)
        if normalizer is None:
            return WebhookOutcome(status_code=404, accepted=False, reason="unknown_source")
        if len(body) > MAX_WEBHOOK_BYTES:  # before any secret is resolved or HMAC computed
            return WebhookOutcome(status_code=422, accepted=False, reason="payload_too_large")
        lowered = {str(k).lower(): v for k, v in headers.items()}
        signature = next((lowered[h] for h in SIGNATURE_HEADERS if h in lowered), None)
        if signature is None:
            return self._reject(ctx, source, "missing_signature")
        key, problem = self._key(ctx)
        if key is None:
            return self._reject(ctx, source, problem or "secret_unavailable")
        if not verify_signature(key, body, signature):
            return self._reject(ctx, source, "invalid_signature")
        if ctx.is_suspended:
            return WebhookOutcome(status_code=403, accepted=False, reason="tenant_suspended")
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise NormalizeError("payload is not an object")
            events = normalizer(payload, lowered)
        except (ValueError, NormalizeError):
            return WebhookOutcome(status_code=422, accepted=False, reason="unprocessable_payload")
        project, environment = (lowered.get(PROJECT_HEADER) or "")[:200], (lowered.get(ENVIRONMENT_HEADER) or "")[:200]
        indexed = 0
        for event in events:
            update: dict[str, Any] = {}
            if project:
                update["project_id"] = project
            if environment:
                update["environment_id"] = environment
                update["environment_type"] = environment_type_for(environment)
            event = event.model_copy(update=update) if update else event
            when = event.event_time or self._clock()
            self._indexer.index(write_index(ctx, "delivery", when), event.to_document(ctx), event.doc_id(ctx))
            indexed += 1
        return WebhookOutcome(status_code=202, accepted=True, indexed=indexed)

    def import_findings(self, ctx: TenantContext, raw: bytes | str | dict[str, Any] | list[Any], project_id: str,
                        environment_id: str | None = None, resource_id: str | None = None,
                        kind: str | None = None) -> ImportOutcome:
        """Import one scanner report for the caller's tenant. Raises ``PermissionError`` or ``FindingImportError``."""
        if ctx.is_suspended:
            raise PermissionError("suspended tenants are read-only")
        if ctx.role not in _IMPORT_ROLES:
            raise PermissionError("role cannot import security findings")
        now = self._clock()
        result = import_findings(raw, project_id=project_id, environment_id=environment_id, resource_id=resource_id,
                                 kind=kind, observed_at=now)
        for finding in result.findings:
            self._indexer.index(write_index(ctx, "security", now), finding.to_document(ctx), finding.doc_id(ctx))
        self._audit_for(ctx).append("security.findings.imported", "project", project_id,
                                    {"format": result.format, "imported": len(result.findings),
                                     "components": result.components})
        return ImportOutcome(format=result.format, imported=len(result.findings), components=result.components)
