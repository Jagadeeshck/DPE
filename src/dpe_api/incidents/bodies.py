"""Response bodies for incidents and remediations. Free text passes the Redactor."""
from __future__ import annotations

from typing import Any

from dpe.secrets import Redactor


def incident_body(incident: Any, redactor: Redactor) -> dict[str, Any]:
    return {
        "id": incident.id,
        "resource_id": incident.resource_id,
        "environment_id": incident.environment_id,
        "severity": incident.severity,
        "title": redactor.redact_text(incident.title),
        "state": incident.state.value,
        "opened_at": incident.created_at.isoformat(),
        "cleared_at": incident.cleared_at.isoformat() if incident.cleared_at else None,
        "source_ref": incident.source_ref,
    }


def remediation_body(remediation: Any, redactor: Redactor) -> dict[str, Any]:
    """``id`` is the agent's action id (RemediationAction in the contract). ``remediation_id`` selects it."""
    return {
        "id": remediation.action_id,
        "remediation_id": remediation.id,
        "incident_id": remediation.incident_id,
        "environment_id": remediation.environment_id,
        "base_blueprint_version": remediation.base_blueprint_version,
        "summary": redactor.redact_text(remediation.summary),
        "blueprint_diff": remediation.blueprint_diff,
        "impact": redactor.redact_text(remediation.impact),
        "risk": remediation.risk,
        "state": remediation.state,
        "run_id": remediation.run_id,
        "blueprint_id": remediation.blueprint_id,
        "outcome": remediation.outcome,
    }
