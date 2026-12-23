"""Adapter that lets Night_Shift keep its triage reservations in the persistent store (``tenant_repo.triage``).

``reserve`` claims the incident before a runbook is enqueued, so a crash or an audit failure after the enqueue can
never lead to a second enqueue for the same incident. The in-memory SRE repository keeps working for tests: it has
no ``reserve`` and the scheduler writes a placeholder record there instead.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from dpe_obs.sre.models import TriageRecord


class StoreTriage:
    def __init__(self, triage: Any) -> None:
        self._triage = triage

    @staticmethod
    def _record(entry: Any, tenant_id: str = "") -> TriageRecord:
        return TriageRecord(id=entry.incident_id, tenant_id=entry.tenant_id or tenant_id,
                            triaged_at=entry.triaged_at or entry.created_at, cause_kinds=list(entry.cause_kinds),
                            summary=entry.summary, actions=list(entry.actions),
                            pending_decisions=list(entry.pending_decisions))

    def reserve(self, incident_id: str, now: datetime) -> bool:
        """True only for the caller that created the reservation."""
        outcome = self._triage.reserve(incident_id)
        return outcome is not None and bool(outcome[1])

    def get(self, incident_id: str) -> TriageRecord | None:
        entry = self._triage.get(incident_id)
        return self._record(entry) if entry is not None else None

    def create(self, record: TriageRecord) -> TriageRecord:
        entry = self._triage.complete(record.id, record.cause_kinds, record.summary, record.actions,
                                      record.pending_decisions)
        return self._record(entry) if entry is not None else record

    def list(self) -> list[TriageRecord]:
        return [self._record(e) for e in self._triage.list() if e.state == "done"]
