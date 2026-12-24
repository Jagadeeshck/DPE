from __future__ import annotations
import json
from typing import Any
import pytest
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_agents.incident import IncidentAnalysisAgent
from dpe_agents.llm import RedactingLLMProvider
from dpe_agents.registry import AgentRegistry
from dpe_agents.service import AgentService
from dpe_api.dependencies import get_redactor
from dpe_api.routes_agents import get_full_agent_service
REQUIREMENT = {"use_case": "Stream orders", "cloud_provider": "AWS", "environment_type": "Production",
               "expected_data_volume_gb_per_day": 100, "preferred_components": ["Kafka"]}
DESIGN_TYPES = ["requirement", "architecture", "security", "cost", "iac", "validation"]
SECRET_TEXT = "password=hunter2-not-a-real-secret"
EVIDENCE = [{"source": "kafka/broker-1", "time": "2025-01-01T00:00:00Z", "metric": "consumer_lag", "value": "9"}]
def post(world, path: str, body: Any, tenant: str = "a", role: str = "admin"):
    return world.client.post(path, headers=world.headers(tenant, role), json=body)
def ctx(world, tenant: str = "a") -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin)
class FakeLLM:
    def __init__(self, reply: str | None = "ok") -> None:
        self.reply, self.prompts = reply, []
    def complete(self, prompt: str, tools=None) -> str:
        self.prompts.append(prompt)
        if self.reply is None:
            raise RuntimeError("llm down")
        return self.reply
def use_llm(world, llm: FakeLLM) -> None:
    provider = RedactingLLMProvider(llm, lambda p, t=None: "deterministic", Redactor(), timeout=5)

    def service() -> AgentService:
        registry = AgentRegistry()
        registry.register(IncidentAnalysisAgent(provider))
        return AgentService(registry, world.repo, Redactor())
    world.client.app.dependency_overrides[get_full_agent_service] = service
def test_workflow_example_and_openapi(world) -> None:
    paths = world.client.app.openapi()["paths"]
    assert "post" in paths["/v1/agents/workflow"] and "post" in paths["/v1/agents/{type}"]
    resp = post(world, "/v1/agents/workflow", REQUIREMENT)
    assert resp.status_code == 200
    body = resp.json()
    assert body["fallback"] is True and body["task_id"]
    assert body["output"]["blueprint"]["cloud_provider"] == "aws"
    assert body["output"]["approval_requirement"]["required"] is True
@pytest.mark.parametrize("agent_type", DESIGN_TYPES)
def test_each_design_agent_runs(world, agent_type: str) -> None:
    resp = post(world, f"/v1/agents/{agent_type}", REQUIREMENT)
    assert resp.status_code == 200, resp.text
    assert resp.json()["fallback"] is True and "summary" in resp.json()["output"]
def test_ops_and_incident_agents_run(world) -> None:
    ops = post(world, "/v1/agents/ops", {"logs": "AccessDenied while applying", "failing_step": "plan"})
    assert ops.status_code == 200 and "summary" in ops.json()["output"]
    analysis = post(world, "/v1/agents/incident_analysis", {"incident_id": "i1", "title": "lag", "evidence": EVIDENCE})
    assert analysis.status_code == 200 and analysis.json()["output"]["causes"][0]["kind"] == "throughput"
def test_unknown_type_is_404_and_invalid_requirement_422(world) -> None:
    assert post(world, "/v1/agents/nope", {}).status_code == 404
    assert post(world, "/v1/agents/cost", {"use_case": "x"}).status_code == 422
    assert post(world, "/v1/agents/workflow", {**REQUIREMENT, "extra": 1}).status_code == 422
@pytest.mark.parametrize("path", ["/v1/agents/workflow", "/v1/agents/cost"])
def test_body_tenant_mismatch_is_403_and_own_tenant_accepted(world, path: str) -> None:
    other = world.tenant_ids["b"]
    assert post(world, path, {**REQUIREMENT, "tenant_id": other}).status_code == 403
    assert post(world, path, {**REQUIREMENT, "tenant_id": world.tenant_ids["a"]}).status_code == 200
@pytest.mark.parametrize("path", ["/v1/agents/workflow", "/v1/agents/cost"])
def test_viewer_is_403_and_suspended_tenant_is_403(world, path: str) -> None:
    assert post(world, path, REQUIREMENT, role="viewer").status_code == 403
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = post(world, path, REQUIREMENT)
    assert resp.status_code == 403
@pytest.mark.parametrize("path", ["/v1/agents/workflow", "/v1/agents/cost"])
def test_quota_exhausted_is_429(world, path: str) -> None:
    world.client.put("/v1/quotas", headers=world.headers("a"), json={"name": "agent_calls", "limit": 0})
    resp = post(world, path, REQUIREMENT)
    assert resp.status_code == 429 and resp.json()["detail"]["quota"] == "agent_calls"
    assert post(world, path, REQUIREMENT, tenant="b").status_code == 200


def audit_events(world, tenant: str) -> list[Any]:
    return world.repo.for_tenant(ctx(world, tenant)).audit.list()
def test_usage_and_audit_are_recorded_under_the_caller_tenant_only(world) -> None:
    resp = post(world, "/v1/agents/workflow", REQUIREMENT)
    task_id = resp.json()["task_id"]
    a_events, b_events = audit_events(world, "a"), audit_events(world, "b")
    assert {"agent.run.started", "agent.run.completed"} <= {e.action for e in a_events}
    assert not [e for e in b_events if e.action.startswith("agent.")]
    usage = world.client.get("/v1/usage", headers=world.headers("b")).json()
    assert usage["totals"].get("agent_call", 0) == 0
    assert world.client.get("/v1/usage", headers=world.headers("a")).json()["totals"]["agent_call"] == 1
    assert world.repo.for_tenant(ctx(world, "b")).agent_tasks.get(task_id) is None
    assert world.repo.for_tenant(ctx(world, "a")).agent_tasks.get(task_id) is not None
def test_secret_never_reaches_the_llm_or_the_stored_records(world) -> None:
    llm = FakeLLM("summary")
    use_llm(world, llm)
    resp = post(world, "/v1/agents/incident_analysis",
                {"incident_id": "i1", "title": f"lag {SECRET_TEXT}", "evidence": EVIDENCE})
    assert resp.status_code == 200 and resp.json()["fallback"] is False
    assert llm.prompts and not any("hunter2" in p for p in llm.prompts)
    task = world.repo.for_tenant(ctx(world)).agent_tasks.get(resp.json()["task_id"])
    stored = json.dumps([task.input, task.output, [e.model_dump(mode="json") for e in audit_events(world, "a")]],
                        default=str)
    assert "hunter2" not in resp.text and "hunter2" not in stored


def test_llm_failure_flags_the_deterministic_fallback(world) -> None:
    use_llm(world, FakeLLM(None))
    resp = post(world, "/v1/agents/incident_analysis", {"incident_id": "i1", "title": "lag", "evidence": EVIDENCE})
    assert resp.status_code == 200 and resp.json()["fallback"] is True
    assert resp.json()["output"]["summary"] == "deterministic"
def test_agent_failure_is_502_with_a_redacted_message(world) -> None:
    class Boom:
        agent_type = "boom"
        permissions = frozenset({"read"})
        def run(self, task, ctx):
            raise RuntimeError(f"failed with {SECRET_TEXT}")
    def service() -> AgentService:
        registry = AgentRegistry()
        registry.register(Boom())
        return AgentService(registry, world.repo, Redactor())
    world.client.app.dependency_overrides[get_full_agent_service] = service
    resp = post(world, "/v1/agents/boom", {})
    assert resp.status_code == 502 and resp.json()["detail"]["code"] == "agent_failed"
    assert "hunter2" not in resp.text
def test_agents_never_create_runs_jobs_or_apply_audit_actions(world) -> None:
    for path in ["/v1/agents/workflow", *[f"/v1/agents/{t}" for t in DESIGN_TYPES]]:
        assert post(world, path, REQUIREMENT).status_code == 200
    assert post(world, "/v1/agents/ops", {"error": "AccessDenied"}).status_code == 200
    tenant_repo = world.repo.for_tenant(ctx(world))
    assert tenant_repo.runs.list() == []
    assert not [e for e in tenant_repo.audit.list() if "apply" in e.action]
    assert all(e.actor_type.value == "agent" for e in tenant_repo.audit.list() if e.action.startswith("agent.run"))
def test_every_registered_agent_declares_allowed_permissions(world) -> None:
    from dpe_agents.contract import ALLOWED_AGENT_PERMISSIONS
    service = get_full_agent_service(world.repo, get_redactor())
    assert sorted(service.registry.types()) == sorted(
        ["incident_analysis", "remediation", "workflow", "ops", *DESIGN_TYPES])
    for name in service.registry.types():
        assert service.registry.get(name).permissions <= ALLOWED_AGENT_PERMISSIONS
