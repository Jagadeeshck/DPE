"""Delivery correlation: which events may have caused an Incident (requirement 19.8)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable

from dpe_obs.delivery.models import DeliveryEvent, parse_time

DEFAULT_WINDOW = timedelta(hours=2)
_RUN_STATUS = {"succeeded": "succeeded", "failed": "failed", "cancelled": "cancelled"}


def correlate(resource_id: str | None, opened_at: datetime, events: Iterable[DeliveryEvent],
              window: timedelta = DEFAULT_WINDOW) -> list[DeliveryEvent]:
    """Events on the same non-empty resource that finished in ``[opened_at - window, opened_at]``, newest first."""
    if not resource_id:
        return []
    earliest = opened_at - window
    matches = [e for e in events
               if e.resource_id == resource_id and e.finished_at is not None and earliest <= e.finished_at <= opened_at]
    return sorted(matches, key=lambda e: e.finished_at, reverse=True)


def delivery_event_from_run(run: Any, resource_id: str | None, environment_type: str = "other",
                            approver: str | None = None) -> DeliveryEvent:
    """Turn one DPE ``DeploymentRun`` into a delivery event (duck-typed: id, project_id, environment_id, action,
    status, error, created_at, updated_at). Apply and destroy runs are deployments, plan runs are pipelines."""
    def text(value: Any) -> str:
        return str(getattr(value, "value", value))

    status = _RUN_STATUS.get(text(run.status), "running")
    created = parse_time(run.created_at)
    finished = parse_time(run.updated_at) if status != "running" else None
    action = text(run.action)
    return DeliveryEvent(
        source="dpe", kind="deployment" if action in ("apply", "destroy") else "pipeline", run_id=str(run.id),
        project_id=str(run.project_id), environment_id=str(run.environment_id), environment_type=environment_type,
        resource_id=resource_id, status=status, pipeline=action, started_at=created, finished_at=finished,
        duration_seconds=(finished - created).total_seconds() if finished and created and finished >= created
        else None,
        error=run.error if status == "failed" else None, approver=approver,
    )
