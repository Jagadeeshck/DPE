"""On-call resolution (requirement 20.14)."""

from __future__ import annotations
from datetime import datetime
from dpe_obs.sre.models import OnCallResolution, OnCallSchedule


def resolve_oncall(schedule: OnCallSchedule, t: datetime) -> OnCallResolution:
    """One primary for time ``t``: among shifts with ``start <= t < end`` the latest start wins, ties go to the
    lowest user id. ``primary`` is ``None`` when no shift covers ``t``. ``escalation`` is the configured escalation
    list, then the remaining rotation users in order of first appearance, without the primary and without duplicates.
    """
    covering = [s for s in schedule.rotation if s.start <= t < s.end]
    primary = None
    if covering:
        latest = max(s.start for s in covering)
        primary = min(s.user_id for s in covering if s.start == latest)
    order: list[str] = []
    for user in [*schedule.escalation, *(s.user_id for s in schedule.rotation)]:
        if user != primary and user not in order:
            order.append(user)
    return OnCallResolution(primary=primary, escalation=order)
