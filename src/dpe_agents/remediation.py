"""RemediationAgent: proposes RemediationActions as Blueprint diffs. It never applies or approves anything."""

from __future__ import annotations
from typing import Any
from dpe.tenancy import TenantContext
from dpe_agents.contract import AgentResult, AgentTask, RemediationAction


def _component_settings(blueprint: dict[str, Any], name: str) -> dict[str, Any] | None:
    for component in blueprint.get("components", []):
        if component.get("name") == name:
            return component.get("settings", {}) or {}
    return None


def _change(setting: str, current: int, new: int) -> dict[str, Any]:
    return {setting: {"from": current, "to": new}}


class RemediationAgent:
    agent_type = "remediation"
    permissions = frozenset({"read", "generate"})

    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult:
        incident_id = task.input.get("incident_id", "")
        blueprint = task.input.get("blueprint", {})
        actions: list[RemediationAction] = []
        for cause in task.input.get("causes", []):
            evidence = cause.get("evidence") or []
            if not evidence:
                continue  # ungrounded causes get no proposal
            component = str(evidence[0].get("source", "")).split("/")[0]
            settings = _component_settings(blueprint, component)
            if settings is None:
                continue
            kind = cause.get("kind")
            if kind == "capacity":
                current = int(settings.get("node_count", 1))
                diff = _change("node_count", current, current + 1)
                summary = f"Add one node to {component}"
                impact, risk = "Higher cost; rolling restart of the component", "medium"
            elif kind == "throughput":
                current = int(settings.get("partitions", 1))
                diff = _change("partitions", current, current * 2)
                summary = f"Double partitions on {component}"
                impact, risk = "Higher parallelism; key ordering across partitions changes", "high"
            else:
                continue
            actions.append(
                RemediationAction(
                    id=f"{incident_id}:{cause['id']}",
                    incident_id=incident_id,
                    summary=summary,
                    blueprint_diff={"update": {component: diff}},
                    impact=impact,
                    risk=risk,
                )
            )
        return AgentResult(
            output={
                "incident_id": incident_id,
                "actions": [a.model_dump() for a in actions],
                "note": "Proposals only. Each enters the plan, policy, approval and apply flow.",
            },
            fallback=True,
        )
