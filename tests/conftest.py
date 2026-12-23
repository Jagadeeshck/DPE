from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _use_worker_database() -> None:
    """Under pytest-xdist, point DPE_TEST_DATABASE_URL at a database owned by this worker (``<name>_gw0``).

    The database is created here when missing, so no state is shared across workers. The migrations
    are applied once per worker by the existing ``postgres_url`` fixture and ``open_repo`` helper.
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    base_url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not worker or not base_url or not re.fullmatch(r"gw\d+", worker):
        return
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    url = make_url(base_url)
    name = f"{url.database}_{worker}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            # Roles are cluster-wide and CREATE DATABASE copies template1, so workers take turns here.
            conn.execute(text("SELECT pg_advisory_lock(727301)"))
            try:
                exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
                if not exists:
                    conn.execute(text(f'CREATE DATABASE "{name}"'))
                for role in ("dpe_app", "dpe_platform"):
                    if not conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
                        conn.execute(text(f"CREATE ROLE {role} NOLOGIN"))
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(727301)"))
    finally:
        admin.dispose()
    os.environ["DPE_TEST_DATABASE_URL"] = url.set(database=name).render_as_string(hide_password=False)


_use_worker_database()

# Wall-clock deadlines make property tests flaky on a loaded or parallel runner. max_examples stays at the
# Hypothesis default or the value each test sets; only the per-example deadline is lifted.
from hypothesis import settings as _hyp_settings  # noqa: E402

_hyp_settings.register_profile("dpe", deadline=None)
_hyp_settings.load_profile("dpe")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Under xdist, spread the long PostgreSQL property tests so each worker's first batch starts with one of them.

    The run lasts about as long as the longest test plus whatever queues behind it on the same worker. The new
    order depends only on the node ids and the worker count, so every worker computes the same list, as xdist
    requires. Serial runs keep the original order.
    """
    workers = getattr(config, "workerinput", {}).get("workercount")
    if not workers:
        return
    heavy = [i for i in items if i.nodeid.startswith("tests/properties/") and "[postgres]" in i.nodeid]
    light = [i for i in items if i not in set(heavy)]
    stride = max(2, len(items) // 4 // workers)
    ordered: list[pytest.Item] = []
    for index, item in enumerate(heavy):
        if index < workers:
            ordered.extend(light[len(ordered) - index:len(ordered) - index + stride - 1])
            ordered.append(item)
    placed = {id(i) for i in ordered}
    ordered.extend(i for i in light if id(i) not in placed)
    ordered.extend(i for i in heavy if id(i) not in placed)
    items[:] = ordered


@pytest.fixture(autouse=True)
def api_auth_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPE_API_TOKEN", "test-admin-token")
    monkeypatch.delenv("DPE_API_USERS", raising=False)
    monkeypatch.delenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", raising=False)


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-admin-token"}
