"""Change window matching, including daily and weekly recurrence."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
from dpe_api.governance.models import ChangeWindow

_PERIODS = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}


def aware(value: datetime) -> datetime:
    """Treat a naive datetime as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def window_contains(window: ChangeWindow, now: datetime) -> bool:
    """True when ``now`` is inside the window. A recurring window repeats from its first start."""
    now, start, end = aware(now), aware(window.start), aware(window.end)
    period = _PERIODS.get(window.recurrence or "")
    if period is None:
        return start <= now <= end
    if now < start:
        return False
    if end - start >= period:
        return True
    shift = ((now - start) // period) * period
    return start + shift <= now <= end + shift
