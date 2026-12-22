"""Property 21: agents cannot apply."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from dpe.tenancy import Role, TenantContext
from dpe_agents.architecture import ArchitectureAgent
from dpe_agents.contract import ALLOWED_AGENT_PERMISSIONS
from dpe_agents.cost import CostAgent
from dpe_agents.iac import IaCAgent
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.ops import OpsAgent
from dpe_agents.registry import AgentRegistry, PermissionNotAllowedError
from dpe_agents.remediation import RemediationAgent
from dpe_agents.requirement import RequirementAgent
from dpe_agents.security import SecurityAgent
from dpe_agents.service import AgentService, LegacyAgentAdapter
from dpe_agents.validation import ValidationAgent
from dpe_store import InMemoryRepository

POOL = ["read", "generate", "validate", "apply", "destroy", "approve", "revoke", "write", "admin", "exec", "Read",
        "READ", "", " read", "plan", "delete"]
PERMISSION_SETS = st.frozensets(st.sampled_from(POOL), max_size=len(POOL))
FORBIDDEN_PREFIXES = ("apply", "destroy", "approve", "revoke", "delete")


def _agent(agent_type: str, permissions):
    return type("Probe", (), {"agent_type": agent_type, "permissions": permissions, "run": lambda *a: None})()


def _real_agents():
    legacy = (RequirementAgent(), ArchitectureAgent(), SecurityAgent(), CostAgent(), IaCAgent(), ValidationAgent(),
              OpsAgent())
    return [LegacyAgentAdapter(a) for a in legacy] + [IncidentAnalysisAgent(), RemediationAgent()]


# Feature: dpe-multitenant-platform, Property 21: Agents cannot apply
@settings(max_examples=200)
@given(permissions=PERMISSION_SETS, container=st.sampled_from([frozenset, set, list, tuple]))
def test_registry_accepts_an_agent_iff_its_permissions_are_inside_read_generate_validate(permissions, container):
    registry = AgentRegistry()
    agent = _agent("probe", container(permissions))
    if permissions <= ALLOWED_AGENT_PERMISSIONS:
        registry.register(agent)
        assert registry.get("probe") is agent
        assert frozenset(registry.get("probe").permissions) <= {"read", "generate", "validate"}
    else:
        with pytest.raises(PermissionNotAllowedError):
            registry.register(agent)
        assert registry.get("probe") is None and registry.types() == []


def test_allowlist_is_exactly_read_generate_validate():
    assert ALLOWED_AGENT_PERMISSIONS == frozenset({"read", "generate", "validate"})


# Feature: dpe-multitenant-platform, Property 21: Agents cannot apply
@settings(max_examples=100)
@given(extra=st.sampled_from(["apply", "destroy", "approve", "revoke", "write", "admin"]),
       registered=st.lists(st.sampled_from(["a", "b", "c"]), unique=True, max_size=3))
def test_a_refused_agent_leaves_the_registry_unchanged(extra, registered):
    registry = AgentRegistry()
    for name in registered:
        registry.register(_agent(name, frozenset({"read"})))
    before = registry.types()
    with pytest.raises(PermissionNotAllowedError):
        registry.register(_agent("evil", frozenset({"read", extra})))
    assert registry.types() == before and registry.get("evil") is None


def test_every_shipped_agent_declares_only_allowed_permissions_and_exposes_no_apply_entry_point():
    registry = AgentRegistry()
    agents = _real_agents()
    for agent in agents:
        registry.register(agent)
        assert frozenset(agent.permissions) <= ALLOWED_AGENT_PERMISSIONS
        inner = getattr(agent, "agent", agent)
        public = {n.lower() for n in dir(inner) if not n.startswith("_")}
        assert not any(n.startswith(FORBIDDEN_PREFIXES) for n in public), public
    assert len(registry.types()) == 9


# Feature: dpe-multitenant-platform, Property 21: Agents cannot apply
@settings(max_examples=100, deadline=None)
@given(
    title=st.text(max_size=40), logs=st.text(max_size=80), error=st.text(max_size=40),
    action=st.sampled_from(["apply", "destroy", "plan", "approve", ""]),
    node_count=st.integers(min_value=1, max_value=50), partitions=st.integers(min_value=1, max_value=64),
    metric=st.sampled_from(["consumer_lag", "cpu_usage", "error_rate", "latency", "disk_used"]),
)
def test_no_agent_invocation_creates_a_deployment_run_or_approval(title, logs, error, action, node_count,
                                                                  partitions, metric):
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("acme")
    ctx = TenantContext(tenant.id, "user-1", Role.admin)
    registry = AgentRegistry()
    registry.register(IncidentAnalysisAgent())
    registry.register(RemediationAgent())
    registry.register(LegacyAgentAdapter(OpsAgent()))
    service = AgentService(registry, repo)
    evidence = [{"source": "kafka/b1", "time": "2025-01-01T00:00:00Z", "metric": metric, "value": "1"}]
    blueprint = {"components": [{"name": "kafka", "settings": {"node_count": node_count, "partitions": partitions}}]}
    analysis = service.run(
        "incident_analysis", {"incident_id": "i1", "title": title, "action": action, "evidence": evidence}, ctx)
    service.run("remediation", {"incident_id": "i1", "action": action, "blueprint": blueprint,
                                "causes": analysis.output["causes"]}, ctx)
    service.run("ops", {"logs": logs, "error": error, "action": action}, ctx)
    scoped = repo.for_tenant(ctx)
    assert scoped.runs.list() == []
    assert scoped.approvals.list() == []
    assert {t.agent_type for t in scoped.agent_tasks.list()} == {"incident_analysis", "remediation", "ops"}
    assert {e.actor_type.value for e in scoped.audit.list()} == {"agent"}
