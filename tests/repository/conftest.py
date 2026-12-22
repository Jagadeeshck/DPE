from __future__ import annotations

import os

import pytest
from dpe_store import InMemoryRepository
from repo_helpers import make_ctx

DATABASE_URL_ENV = "DPE_TEST_DATABASE_URL"


@pytest.fixture(scope="session")
def postgres_url():
    """Owner-level URL of a disposable PostgreSQL database, with the migrations applied (see README.md)."""
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        pytest.skip(f"{DATABASE_URL_ENV} is not set")
    from dpe_store.migrate import upgrade

    upgrade(url)
    return url


@pytest.fixture(params=["memory", "postgres"])
def repo(request):
    if request.param == "memory":
        yield InMemoryRepository()
        return
    from dpe_store.postgres import PostgresRepository

    repository = PostgresRepository(request.getfixturevalue("postgres_url"))
    yield repository
    repository.dispose()


@pytest.fixture
def ctx_a(repo):
    return make_ctx(repo, "a")


@pytest.fixture
def ctx_b(repo):
    return make_ctx(repo, "b")


@pytest.fixture
def env_a(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("orders")
    return t.environments.create(project.id, "dev")
