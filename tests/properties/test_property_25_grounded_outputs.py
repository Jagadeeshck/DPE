"""Property 25: analysis and remediation outputs are grounded."""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from dpe.tenancy import Role, TenantContext
from dpe_agents.contract import AgentTask
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.ops import OpsAgent
from dpe_agents.remediation import RemediationAgent

CTX = TenantContext("tenant-a", "user-1", Role.builder)
COMPONENTS = st.from_regex(r"[a-z][a-z0-9-]{0,12}", fullmatch=True)
METRICS = st.one_of(
    st.sampled_from(["consumer_lag", "cpu_usage", "memory_pct", "disk_saturation", "error_rate", "5xx_count",
                     "jobs_failed", "latency_p99", "up"]),
    st.from_regex(r"[a-z_]{1,20}", fullmatch=True),
)
EVIDENCE = st.builds(
    lambda component, host, metric, value: {
        "source": f"{component}/{host}", "time": "2025-01-01T00:00:00Z", "metric": metric, "value": str(value)},
    COMPONENTS, st.from_regex(r"[a-z0-9]{1,6}", fullmatch=True), METRICS, st.integers(min_value=0, max_value=10**6),
)
EVIDENCE_LISTS = st.lists(EVIDENCE, max_size=8)
STEPS = st.from_regex(r"[A-Za-z][A-Za-z0-9_.:-]{0,30}", fullmatch=True)


def _run(agent, payload: dict) -> dict:
    return agent.run(AgentTask(tenant_id=CTX.tenant_id, agent_type=agent.agent_type, input=payload), CTX).output


def _analyse(evidence: list[dict]) -> list[dict]:
    return _run(IncidentAnalysisAgent(), {"incident_id": "inc-1", "evidence": evidence})["causes"]


# Feature: dpe-multitenant-platform, Property 25: Analysis and remediation outputs are grounded
@settings(max_examples=200)
@given(evidence=EVIDENCE_LISTS)
def test_every_probable_cause_references_supplied_evidence(evidence):
    causes = _analyse(evidence)
    assert (causes == []) == (evidence == [])
    seen = [dict(e) for e in evidence]
    referenced = []
    for cause in causes:
        assert len(cause["evidence"]) >= 1
        for item in cause["evidence"]:
            assert {"source", "time", "metric"} <= set(item) and item["source"] and item["metric"]
            assert item in seen, "evidence must come from the supplied items, never be invented"
            referenced.append(item)
    # Every supplied item supports some cause.
    assert sorted(map(repr, referenced)) == sorted(map(repr, seen))


# Feature: dpe-multitenant-platform, Property 25: Analysis and remediation outputs are grounded
@settings(max_examples=200)
@given(evidence=EVIDENCE_LISTS, ungrounded=st.lists(st.sampled_from(["capacity", "throughput", "errors"]), max_size=3),
       node_count=st.integers(min_value=1, max_value=40), partitions=st.integers(min_value=1, max_value=64),
       extra_components=st.lists(COMPONENTS, max_size=3))
def test_every_remediation_action_has_impact_risk_and_a_grounded_cause(evidence, ungrounded, node_count, partitions,
                                                                       extra_components):
    causes = _analyse(evidence)
    causes += [{"id": f"cause-{kind}-x", "kind": kind, "description": "x", "evidence": []} for kind in ungrounded]
    components = {e["source"].split("/")[0] for e in evidence} | set(extra_components)
    blueprint = {"components": [
        {"name": name, "settings": {"node_count": node_count, "partitions": partitions}} for name in sorted(components)
    ]}
    output = _run(RemediationAgent(), {"incident_id": "inc-1", "blueprint": blueprint, "causes": causes})
    grounded_ids = {c["id"] for c in causes if c["evidence"]}
    ids = [a["id"] for a in output["actions"]]
    assert len(ids) == len(set(ids))
    for action in output["actions"]:
        assert action["impact"].strip() and action["risk"] in ("low", "medium", "high")
        assert action["summary"].strip() and action["blueprint_diff"]["update"]
        assert action["incident_id"] == "inc-1"
        assert action["id"].split(":", 1)[1] in grounded_ids
    assert not any(i.split(":", 1)[1].endswith("-x") for i in ids), "an ungrounded cause got a proposal"


# Feature: dpe-multitenant-platform, Property 25: Analysis and remediation outputs are grounded
@settings(max_examples=200)
@given(step=STEPS, logs=st.text(max_size=120), error=st.text(max_size=60),
       hint=st.sampled_from(["", "AccessDenied", "timeout", "invalid", "permission", "validation"]))
def test_every_operations_suggestion_references_the_failing_step(step, logs, error, hint):
    context = {"failing_step": step, "logs": f"{logs} {hint}", "error": f"{error} {hint}"}
    suggestions = OpsAgent().run(context).result["suggestions"]
    assert suggestions
    assert all(step in suggestion for suggestion in suggestions)
