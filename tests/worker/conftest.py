from __future__ import annotations

import os

import pytest

from dpe_store import InMemoryRepository

DATABASE_URL_ENV = "DPE_TEST_DATABASE_URL"


@pytest.fixture(scope="session")
def postgres_url():
    """Owner-level URL of a disposable PostgreSQL database with the migrations applied."""
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        pytest.skip(f"{DATABASE_URL_ENV} is not set")
    from dpe_store.migrate import upgrade
    upgrade(url)
    return url


@pytest.fixture(params=["memory", "postgres"])
def repo(request):
    """Memory and PostgreSQL repositories. The jobs table is emptied first: the queue claims across tenants."""
    if request.param == "memory":
        yield InMemoryRepository()
        return
    from sqlalchemy import text

    from dpe_store.postgres import PostgresRepository
    repository = PostgresRepository(request.getfixturevalue("postgres_url"))
    with repository.engine.begin() as conn:
        conn.execute(text("DELETE FROM jobs"))
    yield repository
    repository.dispose()


@pytest.fixture
def queue_factory(repo):
    """Build a job queue of the repository's kind with an injected clock."""
    def build(clock):
        if isinstance(repo, InMemoryRepository):
            from dpe_worker import InMemoryJobQueue
            return InMemoryJobQueue(repo, clock.now)
        from dpe_worker import PostgresJobQueue
        return PostgresJobQueue(repo, clock.now)
    return build
