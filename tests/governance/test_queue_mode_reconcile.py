"""Queue mode: the worker and the scheduled tick reconcile governed applies (memory and PostgreSQL)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from dpe.secrets import Redactor, SecretResolver
from dpe_api.governance.deps import GovernanceServices, build_governance_for_job
from dpe_store import InMemoryRepository
from dpe_store.models import (
    ChangeRequestState, EnvironmentType, RunAction, RunStatus, StateBackendStatus, StateBackendStrategy,
)
from dpe_worker import InMemoryJobQueue, JobResult, PostgresJobQueue
from dpe_worker.scheduled import GovernanceCatchUp

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "worker"))
from gov_fakes import FakeServiceNow  # noqa: E402
from worker_world import START, FakeClock, ScriptedRunner, make_world, make_worker  # noqa: E402

TICKET = "CHG0000042"


@pytest.fixture(params=["memory", "postgres"])
def repo(request):
    if request.param == "memory":
        yield InMemoryRepository()
        return
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("DPE_TEST_DATABASE_URL is not set")
    from sqlalchemy import text
    from dpe_store.migrate import upgrade
    from dpe_store.postgres import PostgresRepository
    upgrade(url)
    repository = PostgresRepository(url)
    with repository.engine.begin() as conn:
        conn.execute(text("DELETE FROM jobs"))
    yield repository
    repository.dispose()


def _queue(repo, clock):
    if isinstance(repo, InMemoryRepository):
        return InMemoryJobQueue(repo, clock.now)
    return PostgresJobQueue(repo, clock.now)


def governed_apply(repo):
    """A tenant with a production environment, a succeeded plan, a change request with a ticket and a queued apply."""
    world = make_world(repo)
    t = world.t
    env = t.environments.create(world.project_id, "prod", EnvironmentType.production, region="eu-west-1",
                                account_id=world.account.id)
    backend = t.state_backends.create(env.id, StateBackendStrategy.tenant_account,
                                      {"bucket": "tenant-state", "lock_table": "tenant-locks"})
    t.state_backends.set_status(backend.id, StateBackendStatus.active, START)
    blueprint = t.blueprints.create_version(world.project_id, env.id, world.blueprint.components)
    plan = t.runs.create(blueprint.id, RunAction.plan)
    t.runs.transition(plan.id, RunStatus.running)
    t.runs.transition(plan.id, RunStatus.succeeded)
    cr = t.change_requests.create(env.id, plan.id, blueprint.version,
                                  {"policy_results": [{"rule_id": "r1", "passed": True}]}, ticket_ref=TICKET)
    apply_run = t.runs.create(blueprint.id, RunAction.apply, plan_run_id=plan.id)
    t.change_requests.update(cr.id, apply_run_id=apply_run.id)
    return world, cr, apply_run


def _services(ticket: FakeServiceNow) -> GovernanceServices:
    return GovernanceServices(ticket_client_factory=ticket.factory(), ticket_cache_seconds=0.0)


def _factory(repo, ticket: FakeServiceNow, only: str | None = None):
    """``only`` limits the factory to one tenant: a shared PostgreSQL database holds other tests' tenants."""
    services = _services(ticket)

    def build(tenant_id):
        if only is not None and tenant_id != only:
            return None
        return build_governance_for_job(repo, tenant_id, SecretResolver(), Redactor(), services)
    return build


def _run(world, repo, governance, ok=True):
    clock = FakeClock()
    runner = ScriptedRunner([JobResult(ok, None if ok else "terraform_failed", False, outputs={"x": "y"})])
    worker, queue = make_worker(world, runner, queue=_queue(repo, clock), clock=clock, governance=governance)
    return worker, queue


def test_worker_closes_the_change_request_stores_evidence_and_updates_the_ticket(repo):
    world, cr, apply_run = governed_apply(repo)
    ticket = FakeServiceNow()
    worker, queue = _run(world, repo, _factory(repo, ticket))
    queue.enqueue(apply_run.id, world.ctx)
    assert worker.run_until_idle() == 1
    closed = world.t.change_requests.get(cr.id)
    assert closed.state == ChangeRequestState.applied
    assert world.t.evidence.get_for(cr.id) is not None
    assert [n for n, _ in ticket.updates] == [TICKET]


def test_failed_apply_closes_as_failed(repo):
    world, cr, apply_run = governed_apply(repo)
    worker, queue = _run(world, repo, _factory(repo, FakeServiceNow()), ok=False)
    queue.enqueue(apply_run.id, world.ctx)
    worker.run_until_idle()
    assert world.t.change_requests.get(cr.id).state == ChangeRequestState.failed


def test_without_a_governance_factory_the_change_request_stays_open(repo):
    world, cr, apply_run = governed_apply(repo)
    worker, queue = _run(world, repo, None)
    queue.enqueue(apply_run.id, world.ctx)
    worker.run_until_idle()
    assert world.t.change_requests.get(cr.id).state == ChangeRequestState.open


def test_scheduled_tick_retries_a_failed_ticket_update_and_is_idempotent(repo):
    world, cr, apply_run = governed_apply(repo)
    ticket = FakeServiceNow()
    ticket.fail_updates = True
    governance = _factory(repo, ticket, only=world.ctx.tenant_id)
    worker, queue = _run(world, repo, governance)
    queue.enqueue(apply_run.id, world.ctx)
    worker.run_until_idle()
    assert world.t.change_requests.get(cr.id).state == ChangeRequestState.applied
    assert ticket.updates == []
    ticket.fail_updates = False
    tick = GovernanceCatchUp(repo, governance, clock=FakeClock().now).tick()
    assert [n for n, _ in ticket.updates] == [TICKET]
    assert tick.tenants[world.ctx.tenant_id].reconciled >= 1
    again = GovernanceCatchUp(repo, governance, clock=FakeClock().now).tick()
    assert again.tenants[world.ctx.tenant_id].reconciled == 0
    assert len(ticket.updates) == 1


def test_scheduled_tick_closes_a_change_request_the_worker_did_not_finalize(repo):
    world, cr, apply_run = governed_apply(repo)
    worker, queue = _run(world, repo, None)
    queue.enqueue(apply_run.id, world.ctx)
    worker.run_until_idle()
    assert world.t.change_requests.get(cr.id).state == ChangeRequestState.open
    ticket = FakeServiceNow()
    tick = GovernanceCatchUp(repo, _factory(repo, ticket, only=world.ctx.tenant_id), clock=FakeClock().now).tick()
    assert tick.tenants[world.ctx.tenant_id].reconciled >= 1
    assert world.t.change_requests.get(cr.id).state == ChangeRequestState.applied
    assert world.t.evidence.get_for(cr.id) is not None


def test_another_tenants_change_requests_are_untouched(repo):
    a, cr_a, run_a = governed_apply(repo)
    b, cr_b, run_b = governed_apply(repo)
    worker, queue = _run(a, repo, _factory(repo, FakeServiceNow()))
    queue.enqueue(run_a.id, a.ctx)
    worker.run_until_idle()
    assert a.t.change_requests.get(cr_a.id).state == ChangeRequestState.applied
    assert b.t.change_requests.get(cr_b.id).state == ChangeRequestState.open
    assert b.t.evidence.get_for(cr_b.id) is None


def test_governance_failure_never_fails_the_job(repo):
    world, cr, apply_run = governed_apply(repo)

    def broken(tenant_id):
        raise RuntimeError("boom")

    worker, queue = _run(world, repo, broken)
    queue.enqueue(apply_run.id, world.ctx)
    assert worker.run_until_idle() == 1
    assert world.t.runs.get(apply_run.id).status == RunStatus.succeeded


def test_evidence_uses_the_policy_results_stored_on_the_change_request(repo):
    world, cr, apply_run = governed_apply(repo)
    worker, queue = _run(world, repo, _factory(repo, FakeServiceNow()))
    queue.enqueue(apply_run.id, world.ctx)
    worker.run_until_idle()
    content = world.t.evidence.get_for(cr.id).content
    assert "r1" in str(content)
