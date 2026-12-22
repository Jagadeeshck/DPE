"""OpenTelemetry spans and metrics for Deployment_Run state changes. Telemetry never breaks the run."""
from __future__ import annotations

import logging
from typing import Any

from dpe.tenancy import TenantContext

logger = logging.getLogger(__name__)


def _otel_handles() -> tuple[Any, Any]:
    try:
        from opentelemetry import metrics, trace
    except ImportError:
        return None, None
    return trace.get_tracer("dpe.run"), metrics.get_meter("dpe.run")


class RunTelemetry:
    """Emit one span and one counter increment per transition. Tracer and meter are injectable for tests."""

    def __init__(self, tracer: Any = None, meter: Any = None) -> None:
        if tracer is None and meter is None:
            tracer, meter = _otel_handles()
        self._tracer = tracer
        self._counter = meter.create_counter("dpe.run.transitions") if meter is not None else None

    def record_transition(self, ctx: TenantContext, run_id: str, project: str, environment: str,
                          from_state: str | None, to_state: str) -> None:
        attributes = {
            "dpe.tenant": ctx.tenant_id, "dpe.project": project, "dpe.environment": environment,
            "dpe.run_id": run_id, "dpe.run.from_state": from_state or "", "dpe.run.to_state": to_state,
        }
        try:
            if self._tracer is not None:
                with self._tracer.start_as_current_span("dpe.run.transition", attributes=attributes):
                    pass
            if self._counter is not None:
                self._counter.add(1, attributes)
        except Exception as exc:  # noqa: BLE001
            logger.warning("run telemetry failed (%s)", type(exc).__name__)
