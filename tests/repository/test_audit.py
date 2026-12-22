from __future__ import annotations

import dataclasses

from dpe.tenancy import ActorType
from dpe_store.audit_chain import GENESIS_HASH


def test_each_mutation_appends_one_audit_event(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("orders")
    t.projects.update(project.id, description="changed")
    actions = [e.action for e in t.audit.list(resource_type="project", resource_id=project.id)]
    assert actions == ["project.created", "project.updated"]


def test_reads_do_not_audit(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("orders")
    before = len(t.audit.list())
    t.projects.get(project.id)
    t.projects.list()
    assert len(t.audit.list()) == before


def test_audit_carries_actor_from_context(repo, ctx_a):
    agent_ctx = dataclasses.replace(ctx_a, actor_type=ActorType.agent, user_id="architecture-agent")
    repo.for_tenant(agent_ctx).projects.create("proposed")
    event = repo.for_tenant(ctx_a).audit.list()[-1]
    assert (event.actor_type, event.actor_id, event.tenant_id) == (ActorType.agent, "architecture-agent",
                                                                   ctx_a.tenant_id)


def test_hash_chain_is_valid_and_per_tenant(repo, ctx_a, ctx_b):
    for name in ("one", "two", "three"):
        repo.for_tenant(ctx_a).projects.create(name)
    repo.for_tenant(ctx_b).projects.create("b")

    events = repo.for_tenant(ctx_a).audit.list()
    assert [e.seq for e in events] == [1, 2, 3]
    assert events[0].prev_hash == GENESIS_HASH
    assert all(later.prev_hash == earlier.hash for earlier, later in zip(events, events[1:]))
    assert repo.for_tenant(ctx_a).audit.first_broken_link() is None
    assert repo.for_tenant(ctx_b).audit.list()[0].seq == 1


def test_tampering_is_detected(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    for name in ("one", "two", "three"):
        t.projects.create(name)
    chain = repo._data.audit[ctx_a.tenant_id]
    chain[1] = chain[1].model_copy(update={"action": "project.deleted"})
    assert t.audit.first_broken_link() == 2


def test_audit_metadata_is_redacted(repo, ctx_a):
    event = repo.for_tenant(ctx_a).audit.append("test.event", "thing", "1", {"password": "hunter2", "name": "ok"})
    assert event.metadata["password"] != "hunter2" and event.metadata["name"] == "ok"


def test_audit_repo_has_no_update_or_delete(repo, ctx_a):
    audit = repo.for_tenant(ctx_a).audit
    assert not any(hasattr(audit, name) for name in ("update", "delete", "remove", "clear"))
