from __future__ import annotations
import time
import pytest
from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus
from dpe_agents.contract import AgentTask
from dpe_agents.iac import IaCAgent
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.llm import Redactor, RedactingLLMProvider
from dpe_agents.registry import AgentRegistry, PermissionNotAllowedError
from dpe_agents.remediation import RemediationAgent
from dpe_agents.service import AgentService, LegacyAgentAdapter
from dpe_agents.tasks import InMemoryAgentTaskStore
from dpe_agents.validation import ValidationAgent
from dpe_store import InMemoryRepository, TenantSuspendedError

SECRET = "Sup3rS3cretValue!"


class FakeLLM:
    def __init__(self, reply: str = "llm summary", delay: float = 0.0, fail: bool = False) -> None:
        self.prompts: list[str] = []
        self.reply, self.delay, self.fail = reply, delay, fail

    def complete(self, prompt, tools=None):
        self.prompts.append(prompt)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        return self.reply


def _fallback(prompt, tools=None):
    return "deterministic"


def _provider(llm, redactor=None, timeout=1.0):
    return RedactingLLMProvider(llm, _fallback, redactor or Redactor(), timeout)


EVIDENCE = [
    {"source": "kafka/broker-1", "time": "2025-01-01T00:00:00Z", "metric": "consumer_lag", "value": "9000"},
    {"source": "kafka/broker-1", "time": "2025-01-01T00:01:00Z", "metric": "cpu_usage", "value": "95"},
]
BLUEPRINT = {"components": [{"name": "kafka", "settings": {"node_count": 3, "partitions": 6}}]}


def _setup(llm=None, tenant="t1"):
    repo = InMemoryRepository()
    tenant_obj = repo.platform.tenants.create("acme")
    other = repo.platform.tenants.create("other")
    registry = AgentRegistry()
    registry.register(IncidentAnalysisAgent(_provider(llm) if llm else None))
    registry.register(RemediationAgent())
    registry.register(LegacyAgentAdapter(IaCAgent()))
    service = AgentService(registry, repo, InMemoryAgentTaskStore())
    ctx = TenantContext(tenant_obj.id, "user-1", Role.builder)
    return repo, service, ctx, TenantContext(other.id, "user-2", Role.builder)


def test_registry_refuses_extra_permissions():
    class Bad:
        agent_type = "bad"
        permissions = frozenset({"read", "apply"})

    with pytest.raises(PermissionNotAllowedError):
        AgentRegistry().register(Bad())


def test_registry_accepts_existing_agents():
    registry = AgentRegistry()
    for agent in (IaCAgent(), ValidationAgent()):
        registry.register(LegacyAgentAdapter(agent))
    assert registry.types() == ["iac", "validation"]


def test_llm_fallback_on_error_and_timeout():
    text, fb = _provider(FakeLLM(fail=True)).complete_with_status("hi")
    assert (text, fb) == ("deterministic", True)
    text, fb = _provider(FakeLLM(delay=0.5), timeout=0.05).complete_with_status("hi")
    assert (text, fb) == ("deterministic", True)
    assert _provider(FakeLLM()).complete_with_status("hi") == ("llm summary", False)


def test_secret_value_never_reaches_llm():
    llm = FakeLLM(reply=f"cause found, password={SECRET}")
    repo, service, ctx, _ = _setup(llm)
    service.redactor.add_known(SECRET)
    provider = service.registry.get("incident_analysis").llm
    provider.redactor.add_known(SECRET)
    task = service.run(
        "incident_analysis",
        {
            "incident_id": "i1",
            "title": f"db down, db_password={SECRET}, token: abc12345secret",
            "db_password": SECRET,
            "note": f"connect with {SECRET}",
            "evidence": EVIDENCE,
        },
        ctx,
    )
    assert llm.prompts
    for prompt in llm.prompts:
        assert SECRET not in prompt and "abc12345secret" not in prompt
    stored = service.tasks.for_tenant(ctx).get(task.id)
    assert SECRET not in repr(stored.model_dump())
    assert SECRET not in repr(task.output)
    audit = repo.for_tenant(ctx).audit.list()
    assert SECRET not in repr([e.model_dump(mode="json") for e in audit])


def test_incident_causes_reference_evidence():
    _, service, ctx, _ = _setup(FakeLLM())
    task = service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    causes = task.output["causes"]
    assert {c["kind"] for c in causes} == {"throughput", "capacity"}
    assert all(c["evidence"] for c in causes)
    assert all({"source", "time", "metric"} <= set(e) for c in causes for e in c["evidence"])
    assert task.fallback is False
    empty = service.run("incident_analysis", {"incident_id": "i2", "evidence": []}, ctx)
    assert empty.output["causes"] == [] and empty.fallback is True


def test_incident_fallback_flag_when_llm_fails():
    _, service, ctx, _ = _setup(FakeLLM(fail=True))
    task = service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    assert task.fallback is True and task.output["causes"]


def test_remediation_proposes_blueprint_diff_with_risk():
    _, service, ctx, _ = _setup()
    analysis = service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    ungrounded = {"id": "cause-x", "kind": "capacity", "description": "x", "evidence": []}
    task = service.run(
        "remediation",
        {"incident_id": "i1", "blueprint": BLUEPRINT, "causes": analysis.output["causes"] + [ungrounded]},
        ctx,
    )
    actions = {a["id"]: a for a in task.output["actions"]}
    assert set(actions) == {"i1:cause-capacity", "i1:cause-throughput"}
    assert actions["i1:cause-capacity"]["blueprint_diff"] == {"update": {"kafka": {"node_count": {"from": 3, "to": 4}}}}
    assert actions["i1:cause-throughput"]["risk"] == "high"
    assert all(a["impact"] for a in actions.values())


def test_every_call_is_persisted_audited_and_metered():
    repo, service, ctx, _ = _setup()
    task = service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    stored = service.tasks.for_tenant(ctx).get(task.id)
    assert stored.status == "succeeded" and stored.output == task.output
    tenant_repo = repo.for_tenant(ctx)
    events = tenant_repo.audit.list(resource_type="agent_task", resource_id=task.id)
    assert [e.action for e in events] == ["agent.run.started", "agent.run.completed"]
    assert all(e.actor_type == ActorType.agent for e in events)
    assert len(tenant_repo.usage.list("agent_call")) == 1
    assert tenant_repo.audit.first_broken_link() is None


def test_failed_call_is_recorded():
    repo, service, ctx, _ = _setup()
    with pytest.raises(ValueError):
        bad = {"components": [{"name": "kafka", "settings": {"node_count": "many"}}]}
        cause = {"id": "c", "kind": "capacity", "evidence": [{"source": "kafka"}]}
        service.run("remediation", {"incident_id": "i", "blueprint": bad, "causes": [cause]}, ctx)
    (task,) = service.tasks.for_tenant(ctx).list()
    assert task.status == "failed"
    assert repo.for_tenant(ctx).audit.list(resource_id=task.id)[-1].action == "agent.run.failed"


def test_tasks_are_tenant_isolated():
    repo, service, ctx, other = _setup()
    task = service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    assert service.tasks.for_tenant(other).get(task.id) is None
    assert service.tasks.for_tenant(other).list() == []
    with pytest.raises(ValueError):
        service.tasks.for_tenant(other).save(AgentTask(tenant_id=ctx.tenant_id, agent_type="x"))
    assert repo.for_tenant(other).audit.list(resource_type="agent_task") == []


def test_suspended_tenant_cannot_run_agents():
    repo, service, ctx, _ = _setup()
    repo.platform.tenants.set_status(ctx.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        service.run("incident_analysis", {"incident_id": "i1", "evidence": EVIDENCE}, ctx)
    assert service.tasks.for_tenant(ctx).list() == []
