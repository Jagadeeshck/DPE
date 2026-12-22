"""Night_Shift handover report (requirement 20.12)."""

from __future__ import annotations
from datetime import datetime
from typing import Any, Iterable
from dpe.notice import notice
from dpe_obs.sre.models import HandoverContent, HandoverReport, TriageRecord


def build_handover_content(
    period_start: datetime, period_end: datetime, triage: Iterable[TriageRecord], incidents: Iterable[Any]
) -> HandoverContent:
    """Report for ``[period_start, period_end)``.
    ``incidents_handled``, ``actions_taken`` and ``pending_decisions`` come from triage records made in the period.
    ``open_incidents`` are the unresolved incidents that were handled in the period or opened in it, so no incident
    from outside the period appears. ``incidents`` need ``id``, ``state`` and ``created_at``.
    """
    handled = sorted(
        (t for t in triage if period_start <= t.triaged_at < period_end),
        key=lambda t: (t.triaged_at, t.id),
    )
    handled_ids = {t.id for t in handled}
    open_ids: list[str] = []
    for incident in incidents:
        state = getattr(incident.state, "value", incident.state)
        created = getattr(incident, "created_at", None)
        in_period = incident.id in handled_ids or (created is not None and period_start <= created < period_end)
        if state != "resolved" and in_period and incident.id not in open_ids:
            open_ids.append(incident.id)
    return HandoverContent(
        incidents_handled=[t.id for t in handled],
        actions_taken=[a for t in handled for a in t.actions],
        open_incidents=open_ids,
        pending_decisions=[d for t in handled for d in t.pending_decisions],
        notice=notice(),
    )


def build_handover(
    period_start: datetime, period_end: datetime, triage: Iterable[TriageRecord], incidents: Iterable[Any]
) -> HandoverReport:
    return HandoverReport(
        period_start=period_start,
        period_end=period_end,
        content=build_handover_content(period_start, period_end, triage, incidents),
    )
