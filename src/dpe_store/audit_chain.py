"""Per-tenant hash chain for audit events (repository contract invariant 6)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

from dpe_store.models import AuditEvent

GENESIS_HASH = "0" * 64

_HASHED_FIELDS = (
    "id", "tenant_id", "seq", "created_at", "actor_type", "actor_id", "action", "resource_type", "resource_id",
    "metadata",
)


def canonical(fields: dict[str, Any]) -> str:
    return json.dumps({k: fields[k] for k in _HASHED_FIELDS}, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical(fields)).encode("utf-8")).hexdigest()


def first_broken_link(events: Iterable[AuditEvent]) -> int | None:
    """Return the ``seq`` of the first event whose link is broken, or ``None`` if the chain is intact.

    ``events`` must be the events of a single tenant.
    """
    prev_hash = GENESIS_HASH
    expected_seq = 1
    for event in sorted(events, key=lambda e: e.seq):
        data = event.model_dump(mode="json")
        if event.seq != expected_seq or event.prev_hash != prev_hash or event.hash != compute_hash(prev_hash, data):
            return event.seq
        prev_hash = event.hash
        expected_seq += 1
    return None
