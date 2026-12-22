"""IncidentAnalysisAgent: every claimed cause references evidence read through the ObservabilityGateway."""

from __future__ import annotations
from typing import Any
from dpe.tenancy import TenantContext
from dpe_agents.contract import AgentResult, AgentTask, Evidence
from dpe_agents.llm import RedactingLLMProvider

# (keyword in metric name, cause kind, description). First match wins.
_RULES = [
    (("lag",), "throughput", "Consumers fall behind producers"),
    (("error", "5xx", "failed"), "errors", "Elevated error rate"),
    (("cpu", "memory", "disk", "saturation"), "capacity", "Resource saturation"),
]


def classify(metric: str) -> tuple[str, str]:
    lowered = metric.lower()
    for keywords, kind, description in _RULES:
        if any(k in lowered for k in keywords):
            return kind, description
    return "unknown", "Anomalous metric"


class IncidentAnalysisAgent:
    agent_type = "incident_analysis"
    permissions = frozenset({"read", "generate"})

    def __init__(self, llm: RedactingLLMProvider | None = None) -> None:
        self.llm = llm

    def run(self, task: AgentTask, ctx: TenantContext) -> AgentResult:
        evidence = [Evidence(**e) for e in task.input.get("evidence", [])]
        grouped: dict[str, list[Evidence]] = {}
        descriptions: dict[str, str] = {}
        for item in evidence:
            kind, description = classify(item.metric)
            grouped.setdefault(kind, []).append(item)
            descriptions[kind] = description
        # Causes come only from evidence, so a cause without evidence cannot exist.
        causes: list[dict[str, Any]] = [
            {
                "id": f"cause-{kind}",
                "kind": kind,
                "description": descriptions[kind],
                "evidence": [e.model_dump() for e in items],
            }
            for kind, items in sorted(grouped.items())
        ]
        summary = "; ".join(c["description"] for c in causes) or "No evidence supplied"
        fallback = True
        if self.llm is not None and causes:
            prompt = f"Summarise likely causes for incident {task.input.get('title', '')}: {summary}"
            text, fallback = self.llm.complete_with_status(prompt)
            summary = text or summary
        return AgentResult(
            output={"incident_id": task.input.get("incident_id", ""), "causes": causes, "summary": summary},
            fallback=fallback,
        )
