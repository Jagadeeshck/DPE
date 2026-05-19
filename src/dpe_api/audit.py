from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from dpe.secrets import redact_sensitive_mapping
from dpe_api.models import AuditEvent, AuditEventType


def create_audit_event(
    store,
    event_type,
    summary,
    actor=None,
    project_id=None,
    deployment_id=None,
    agent_task_id=None,
    metadata=None,
) -> AuditEvent:
    redacted_metadata = redact_sensitive_mapping(metadata or {})
    event = AuditEvent(
        id=str(uuid4()),
        event_type=AuditEventType(event_type),
        actor=actor,
        project_id=project_id,
        deployment_id=deployment_id,
        agent_task_id=agent_task_id,
        created_at=datetime.now(UTC),
        summary=summary,
        metadata=redacted_metadata,
    )
    return store.append_audit_event(event)
