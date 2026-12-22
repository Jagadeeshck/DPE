"""Pure health derivation. No fresh evidence means ``unknown``, never ``healthy``."""
from __future__ import annotations

from datetime import datetime, timedelta

from dpe_obs.models import Evidence, HealthStatus, Observation


def _evidence(observations: list[Observation]) -> list[Evidence]:
    ordered = sorted(observations, key=lambda o: o.observed_at, reverse=True)
    return [Evidence(source=o.source, observed_at=o.observed_at, metric=o.metric, value=o.value) for o in ordered]


def derive_health(observations: list[Observation], now: datetime, staleness: timedelta) -> HealthStatus:
    """Derive health from observations.

    An observation is fresh when its age is between zero and ``staleness``. Future-dated observations are ignored.
    Any fresh critical gives ``unhealthy``, any fresh warning gives ``degraded``, otherwise ``healthy``.
    With no fresh observation the state is ``unknown`` and the evidence lists the stale ones.
    """
    fresh = [o for o in observations if timedelta(0) <= now - o.observed_at <= staleness]
    if not fresh:
        stale = [o for o in observations if o.observed_at <= now]
        return HealthStatus(state="unknown", evidence=_evidence(stale))
    if any(o.level == "critical" for o in fresh):
        state = "unhealthy"
    elif any(o.level == "warn" for o in fresh):
        state = "degraded"
    else:
        state = "healthy"
    return HealthStatus(state=state, evidence=_evidence(fresh))
