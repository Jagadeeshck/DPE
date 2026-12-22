"""Shared support for the control-plane, store, provider and policy property tests.

Imported by name from the test files (pytest puts this directory on ``sys.path``). Nothing here is a fixture,
so the sibling property files need no ``conftest.py``.
"""
from __future__ import annotations

import itertools
import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st

from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus
from dpe_store import InMemoryRepository

DATABASE_URL_ENV = "DPE_TEST_DATABASE_URL"

BACKENDS = [
    pytest.param("memory", id="memory"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not os.environ.get(DATABASE_URL_ENV),
                                          reason=f"{DATABASE_URL_ENV} is not set")),
]

PROPERTY_SETTINGS = settings(max_examples=100, deadline=None,
                             suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])

_migrated: set[str] = set()
_migrate_lock = threading.Lock()
_counter = itertools.count(1)


@contextmanager
def open_repo(kind: str) -> Iterator[Any]:
    """A fresh InMemoryRepository, or a PostgresRepository on the migrated test database."""
    if kind == "memory":
        yield InMemoryRepository()
        return
    url = os.environ[DATABASE_URL_ENV]
    with _migrate_lock:
        if url not in _migrated:
            from dpe_store.migrate import upgrade
            upgrade(url)
            _migrated.add(url)
    from dpe_store.postgres import PostgresRepository
    repository = PostgresRepository(url)
    try:
        yield repository
    finally:
        repository.dispose()


def new_ctx(repo: Any, role: Role = Role.admin, actor_type: ActorType = ActorType.user) -> TenantContext:
    """A context for a brand-new tenant, so Hypothesis examples never share data."""
    n = next(_counter)
    tenant = repo.platform.tenants.create(f"prop-tenant-{os.getpid()}-{n}")
    return TenantContext(tenant_id=tenant.id, user_id=f"prop-user-{n}", role=role,
                         tenant_status=TenantStatus.active, actor_type=actor_type)


# Strategies ------------------------------------------------------------------------------------------------

names = st.text(st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=40)

_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2 ** 31), max_value=2 ** 31 - 1),
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=20),
)
json_values = st.recursive(
    _scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
                                min_size=1, max_size=10), children, max_size=3),
    ),
    max_leaves=6,
)
json_objects = st.dictionaries(st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
                                       min_size=1, max_size=10), json_values, max_size=3)

component_dicts = st.fixed_dictionaries(
    {"type": st.sampled_from(["streaming", "rdbms", "search", "object_storage", "compute", "observability"]),
     "mode": st.sampled_from(["managed", "self_managed"])},
    optional={"settings": json_objects, "public": st.booleans(), "name": names},
)

secret_values = st.from_regex(r"[A-Za-z0-9]{8,24}", fullmatch=True).map(lambda s: f"unit-test-{s}")
