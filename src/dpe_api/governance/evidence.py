"""Evidence bundle of a closed change request: plan, policy results, approvals, cost estimate, logs and ticket.

The checksum is the SHA-256 of the canonical JSON of ``content`` (sorted keys, compact separators), so an exported
bundle can be re-parsed and verified without the store.
"""

from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from dpe.notice import notice
from dpe.secrets import Redactor
from dpe_store.models import Approval, ChangeRequestRecord, DeploymentRun


@dataclass(frozen=True)
class EvidenceBundle:
    content: dict[str, Any]
    checksum: str
    notice: str


def canonical_json(content: Mapping[str, Any]) -> str:
    return json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)


def checksum(content: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


def verify(bundle: EvidenceBundle) -> bool:
    """True when the checksum matches the content as it is now."""
    return checksum(bundle.content) == bundle.checksum


def export(bundle: EvidenceBundle) -> dict[str, Any]:
    return {"checksum": bundle.checksum, "content": bundle.content, "notice": bundle.notice}


def build(
    cr_record: ChangeRequestRecord,
    plan_run: DeploymentRun,
    approvals: Iterable[Approval],
    policy_results: Iterable[Mapping[str, Any]],
    cost: Any,
    logs: Iterable[Mapping[str, Any]],
    ticket: Mapping[str, Any] | None,
    redactor: Redactor | None = None,
) -> EvidenceBundle:
    """Assemble the bundle. Everything passes the redactor, so no registered secret value is stored."""
    redactor = redactor or Redactor()
    text = notice()
    content: dict[str, Any] = {
        "change_request": {
            "id": cr_record.id,
            "kind": cr_record.kind.value,
            "state": cr_record.state.value,
            "environment_id": cr_record.environment_id,
            "project_id": cr_record.project_id,
            "blueprint_version": cr_record.blueprint_version,
            "reason": cr_record.reason,
            "requested_by": cr_record.requested_by,
            "apply_run_id": cr_record.apply_run_id,
            "break_glass_approved_by": cr_record.break_glass_approved_by,
        },
        "plan": {
            "run_id": plan_run.id,
            "blueprint_id": plan_run.blueprint_id,
            "blueprint_version": plan_run.blueprint_version,
            "status": plan_run.status.value,
            "summary": cr_record.details.get("plan_summary") or {},
        },
        "policy_results": [dict(r) for r in policy_results],
        "approvals": [
            {
                "id": a.id,
                "type": a.type.value,
                "decision": a.decision.value,
                "approver": a.approver,
                "comment": a.comment,
                "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            }
            for a in approvals
        ],
        "cost_estimate": cost,
        "logs": [dict(line) for line in logs],
        "ticket": dict(ticket) if ticket else None,
        "notice": text,
    }
    content = redactor.redact_values(json.loads(canonical_json(content)))
    return EvidenceBundle(content=content, checksum=checksum(content), notice=text)
