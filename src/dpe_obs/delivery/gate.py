"""Security gate: the status that imported findings produce (requirement 19.7)."""
from __future__ import annotations

from typing import Iterable, Literal

from pydantic import BaseModel, Field

from dpe_obs.delivery.models import SEVERITY_ORDER, SecurityFinding


class GateResult(BaseModel):
    status: Literal["pass", "fail"]
    fail_on: str
    blocking: int = 0
    counts: dict[str, int] = Field(default_factory=dict)


def security_gate(findings: Iterable[SecurityFinding], fail_on: str = "high") -> GateResult:
    """Fail when any finding is at or above ``fail_on``."""
    if fail_on not in SEVERITY_ORDER:
        raise ValueError("unknown severity threshold")
    counts = {severity: 0 for severity in SEVERITY_ORDER}
    for finding in findings:
        counts[finding.severity] += 1
    blocking = sum(n for severity, n in counts.items() if SEVERITY_ORDER[severity] >= SEVERITY_ORDER[fail_on])
    return GateResult(status="fail" if blocking else "pass", fail_on=fail_on, blocking=blocking, counts=counts)
