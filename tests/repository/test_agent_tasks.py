from __future__ import annotations
from datetime import datetime, timezone
import pytest
from dpe.tenancy import ActorType, TenantStatus
from dpe_agents.contract import AgentResult
from dpe_agents.registry import AgentRegistry
from dpe_agents.service import AgentService
from dpe_store import TenantSuspendedError


class _EchoAgent:
    """Minimal agent with plain dict input. The legacy IaC agent needs a blueprint object, which is not storable."""
    agent_type = "echo"
    permissions = frozenset({"read"})

    def run(self, task, ctx):
        return AgentResult(output={"echo": task.input}, fallback=True)


def test_create_get_update_list(repo, ctx_a):
    tasks = repo.for_tenant(ctx_a).agent_tasks
    first = tasks.create("iac", {"project": "orders", "nested": {"n": [1, 2]}})
    second = tasks.create("validation", {})
    assert first.status == "pending" and first.output is None and first.fallback is False
    assert first.tenant_id == ctx_a.tenant_id
    assert tasks.get(first.id) == first
    done_at = datetime.now(timezone.utc)
    updated = tasks.update(first.id, status="succeeded", output={"summary": "ok"}, fallback=True, completed_at=done_at)
    assert updated.status == "succeeded" and updated.output == {"summary": "ok"} and updated.fallback is True
    assert updated.input == first.input and updated.completed_at == done_at
    assert tasks.get(first.id) == updated
    assert [t.id for t in tasks.list()] == [first.id, second.id]
    assert [t.id for t in tasks.list("validation")] == [second.id]
    failed = tasks.update(second.id, status="failed", error="ValueError: bad")
    assert failed.error == "ValueError: bad"


def test_unknown_or_malformed_ids_look_missing(repo, ctx_a):
    tasks = repo.for_tenant(ctx_a).agent_tasks
    assert tasks.get("not-a-uuid") is None
    assert tasks.update("not-a-uuid", status="failed") is None


def test_unknown_update_key_is_rejected(repo, ctx_a):
    tasks = repo.for_tenant(ctx_a).agent_tasks
    task = tasks.create("iac", {})
    with pytest.raises(ValueError):
        tasks.update(task.id, agent_type="other")
    with pytest.raises(ValueError):
        tasks.update(task.id, tenant_id=ctx_a.tenant_id)


def test_cross_tenant_get_update_and_list_look_missing(repo, ctx_a, ctx_b):
    task = repo.for_tenant(ctx_a).agent_tasks.create("iac", {"k": "v"})
    other = repo.for_tenant(ctx_b).agent_tasks
    assert other.get(task.id) is None
    assert other.update(task.id, status="failed") is None
    assert other.list() == []
    assert repo.for_tenant(ctx_a).agent_tasks.get(task.id) == task


def test_suspended_tenant_cannot_write_but_can_read(repo, ctx_a):
    tasks = repo.for_tenant(ctx_a).agent_tasks
    task = tasks.create("iac", {})
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        tasks.create("iac", {})
    with pytest.raises(TenantSuspendedError):
        tasks.update(task.id, status="failed")
    assert tasks.get(task.id) == task


def test_mutations_append_no_audit_event(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    task = t.agent_tasks.create("iac", {})
    t.agent_tasks.update(task.id, status="succeeded", output={})
    assert t.audit.list(resource_type="agent_task") == []


def test_agent_service_persists_and_audits_through_either_backend(repo, ctx_a, ctx_b):
    registry = AgentRegistry()
    registry.register(_EchoAgent())
    service = AgentService(registry, repo)
    result = service.run("echo", {"project": "orders", "api_key": "abcd1234"}, ctx_a)
    t = repo.for_tenant(ctx_a)
    stored = t.agent_tasks.get(result.id)
    assert stored.status == "succeeded" and stored.output == result.output and stored.completed_at is not None
    assert stored.input == {"project": "orders", "api_key": "[REDACTED]"}
    events = t.audit.list(resource_type="agent_task", resource_id=result.id)
    assert [e.action for e in events] == ["agent.run.started", "agent.run.completed"]
    assert all(e.actor_type == ActorType.agent for e in events)
    assert repo.for_tenant(ctx_b).agent_tasks.get(result.id) is None
    assert t.audit.first_broken_link() is None
