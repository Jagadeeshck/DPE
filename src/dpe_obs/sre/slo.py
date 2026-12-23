"""SLO attainment, error budget and burn rate (requirements 20.2, 20.3)."""

from __future__ import annotations
import re
from fractions import Fraction
from datetime import datetime, timedelta
from typing import Any
from dpe.tenancy import TenantContext
from dpe_obs.models import TimeRange
from dpe_obs.sre.models import Alert, Slo, SloStatus

_WINDOW_RE = re.compile(r"^(\d{1,4})([mhdw])\Z")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def compute_slo(target: float, good: int, total: int, burn_threshold: float, slo_id: str | None = None) -> SloStatus:
    """``attainment = good/total``, ``burn = (bad/total)/(1-target)``, ``budget = max(0, 1-burn)``.
    The budget is marked ``exhausted`` when the burn rate is 1 or more. ``alert`` is true iff burn > threshold.
    No events (``total == 0``) gives ``no_data`` with no numbers and no alert.
    """
    if not 0 < target < 1:
        raise ValueError("target must be between 0 and 1, exclusive")
    if total < 0 or good < 0 or good > total:
        raise ValueError("counts must satisfy 0 <= good <= total")
    if total == 0:
        return SloStatus(slo_id=slo_id, status="no_data")
    # Exact arithmetic on the decimal values, so a target met exactly (burn 1) is not misread by float rounding.
    burn = Fraction(total - good, total) / (1 - Fraction(str(target)))
    return SloStatus(
        slo_id=slo_id,
        status="ok",
        attainment=good / total,
        error_budget_remaining=float(max(Fraction(0), 1 - burn)),
        burn_rate=float(burn),
        exhausted=burn >= 1,
        alert=burn > Fraction(str(burn_threshold)),
    )


def parse_window(window: str) -> timedelta:
    """``30d``, ``12h``, ``90m`` or ``4w``."""
    match = _WINDOW_RE.match(window or "")
    if not match or int(match.group(1)) == 0:
        raise ValueError("window must look like 30d, 12h, 90m or 4w")
    return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})


class SloMonitor:
    """Turns a burn rate above the threshold into an ``Alert`` with rule id ``slo-burn:<slo_id>``."""

    def check(self, ctx: TenantContext, slos: list[Slo], gateway: Any, now: datetime) -> list[Alert]:
        alerts: list[Alert] = []
        for slo in slos:
            try:
                window = parse_window(slo.window)
            except ValueError:
                continue
            result = gateway.slo_counts(ctx, slo.id, TimeRange(start=now - window, end=now))
            counts = getattr(result, "data", None)
            if counts is None:
                continue  # unsupported or degraded: never invent a breach
            status = compute_slo(slo.target, counts.good, counts.total, slo.burn_threshold, slo.id)
            if not status.alert:
                continue
            alerts.append(
                Alert(
                    tenant_id=ctx.tenant_id,
                    rule_id=f"slo-burn:{slo.id}",
                    resource_id=slo.resource_id,
                    symptom_key="burn_rate",
                    severity="critical" if status.exhausted else "high",
                    title=f"SLO {slo.id} burn rate {status.burn_rate:.2f} above {slo.burn_threshold:g}",
                    observed_at=now,
                )
            )
        return alerts
