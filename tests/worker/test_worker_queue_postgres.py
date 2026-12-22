"""PostgreSQL-only queue checks: row-level security on ``jobs`` and the roles used by the queue."""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from dpe_store.postgres import PostgresRepository
from dpe_worker import PostgresJobQueue
from worker_world import FakeClock, make_world


@pytest.fixture
def pg(postgres_url):
    repository = PostgresRepository(postgres_url)
    with repository.engine.begin() as conn:
        conn.execute(text("DELETE FROM jobs"))
    yield repository
    repository.dispose()


def _two_jobs(pg):
    clock = FakeClock()
    queue = PostgresJobQueue(pg, clock.now)
    a, b = make_world(pg), make_world(pg)
    ja = queue.enqueue(a.new_run().id, a.ctx)
    jb = queue.enqueue(b.new_run().id, b.ctx)
    return queue, a, b, ja, jb


def test_application_role_sees_only_its_tenants_jobs(pg):
    _, a, b, ja, jb = _two_jobs(pg)
    with pg._session(pg.app_role, a.ctx.tenant_id) as conn:
        ids = {str(r.id) for r in conn.execute(text("SELECT id FROM jobs"))}
    assert ids == {ja.id}


def test_application_role_cannot_insert_a_job_for_another_tenant(pg):
    _, a, b, _, _ = _two_jobs(pg)
    run_b = b.new_run()
    with pytest.raises(DBAPIError):
        with pg._session(pg.app_role, a.ctx.tenant_id) as conn:
            conn.execute(text(
                "INSERT INTO jobs (id, tenant_id, run_id, action, max_attempts, next_attempt_at, requested_by, "
                "requested_role, created_at, updated_at) VALUES (gen_random_uuid(), :t, :r, 'plan', 1, now(), 'u', "
                "'admin', now(), now())"), {"t": b.ctx.tenant_id, "r": run_b.id})


def test_platform_role_claims_across_tenants_but_cannot_insert_or_delete(pg):
    queue, a, b, ja, jb = _two_jobs(pg)
    assert {queue.claim("w1").id, queue.claim("w1").id} == {ja.id, jb.id}
    for statement in ("DELETE FROM jobs", "INSERT INTO jobs (id) VALUES (gen_random_uuid())"):
        with pytest.raises(DBAPIError):
            with pg._session(pg.platform_role) as conn:
                conn.execute(text(statement))


def test_claim_uses_skip_locked(pg):
    queue, _, _, ja, jb = _two_jobs(pg)
    with pg._session(pg.platform_role) as holder:
        held = holder.execute(text("SELECT id FROM jobs ORDER BY created_at, id FOR UPDATE LIMIT 1")).scalar()
        claimed = queue.claim("w2")  # a second connection skips the locked row instead of waiting
    assert claimed is not None and claimed.id != str(held)
