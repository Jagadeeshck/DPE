"""DORA metrics from delivery events (requirements 19.5 and 19.11).

Change failure rate and deployment frequency use production deployment events that finished in the range.
An empty range or no events gives ``no_data``. With events present, a metric that has no inputs is ``None``, never 0.
"""
from __future__ import annotations

import statistics
from datetime import datetime
from typing import Iterable, Literal

from pydantic import BaseModel

from dpe_obs.delivery.models import DeliveryEvent
from dpe_obs.models import TimeRange

SECONDS_PER_DAY = 86400.0


class Dora(BaseModel):
    status: Literal["ok", "no_data"]
    deployment_frequency_per_day: float | None = None
    lead_time_seconds_median: float | None = None
    change_failure_rate: float | None = None
    time_to_restore_seconds_median: float | None = None


def _in_range(event: DeliveryEvent, window: TimeRange) -> bool:
    stamp = event.event_time
    return stamp is not None and window.start <= stamp <= window.end


def compute_dora(events: Iterable[DeliveryEvent], window: TimeRange,
                 incidents: Iterable[tuple[datetime, datetime | None]] = ()) -> Dora:
    """``incidents`` holds (opened_at, cleared_at) pairs. Open incidents carry no restore time."""
    length = (window.end - window.start).total_seconds()
    in_range = [e for e in events if _in_range(e, window)]
    if length <= 0 or not in_range:
        return Dora(status="no_data")
    changes = [e for e in in_range
               if e.is_production_change and e.finished_at is not None and e.status in ("succeeded", "failed")]
    succeeded = [e for e in changes if e.status == "succeeded"]
    lead_times = [(e.finished_at - e.commit_time).total_seconds() for e in succeeded
                  if e.commit_time is not None and e.finished_at >= e.commit_time]
    restores = [(cleared - opened).total_seconds() for opened, cleared in incidents
                if cleared is not None and cleared >= opened and window.start <= opened <= window.end]
    return Dora(
        status="ok",
        deployment_frequency_per_day=len(succeeded) / (length / SECONDS_PER_DAY) if changes else None,
        lead_time_seconds_median=statistics.median(lead_times) if lead_times else None,
        change_failure_rate=(len(changes) - len(succeeded)) / len(changes) if changes else None,
        time_to_restore_seconds_median=statistics.median(restores) if restores else None,
    )
