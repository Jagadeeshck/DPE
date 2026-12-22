"""Quota enforcement is atomic with the create: N racing creates yield exactly ``limit`` successes."""
from __future__ import annotations
import threading
import pytest
from dpe_store import QuotaExceededError
from dpe_store.models import RunAction
THREADS = 8


def _race(call) -> tuple[list, list]:
    barrier = threading.Barrier(THREADS)
    ok: list = []
    denied: list = []
    errors: list = []

    def worker(i: int) -> None:
        barrier.wait()
        try:
            ok.append(call(i))
        except QuotaExceededError as exc:
            denied.append(exc)
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    return ok, denied


def test_projects_quota_is_atomic(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    t.quotas.set("projects", 3)
    ok, denied = _race(lambda i: t.projects.create(f"p{i}", enforce_quota=True))
    assert len(ok) == 3 and len(denied) == THREADS - 3
    assert t.projects.count() == 3
    assert all(e.name == "projects" and e.limit == 3 for e in denied)


def test_environments_quota_is_atomic(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("p")
    t.quotas.set("environments", 2)
    ok, denied = _race(lambda i: t.environments.create(project.id, f"e{i}", enforce_quota=True))
    assert len(ok) == 2 and len(denied) == THREADS - 2
    assert len(t.environments.list()) == 2


def test_concurrent_runs_quota_is_atomic(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    blueprint = t.blueprints.create_version(env_a.project_id, env_a.id, [])
    t.quotas.set("concurrent_runs", 2)
    ok, denied = _race(lambda i: t.runs.create(blueprint.id, RunAction.plan, enforce_quota=True))
    assert len(ok) == 2 and len(denied) == THREADS - 2
    assert len(t.runs.list()) == 2


def test_finished_runs_do_not_count_against_concurrent_runs(repo, ctx_a, env_a):
    from dpe_store.models import RunStatus
    t = repo.for_tenant(ctx_a)
    blueprint = t.blueprints.create_version(env_a.project_id, env_a.id, [])
    t.quotas.set("concurrent_runs", 1)
    first = t.runs.create(blueprint.id, RunAction.plan, enforce_quota=True)
    with pytest.raises(QuotaExceededError):
        t.runs.create(blueprint.id, RunAction.plan, enforce_quota=True)
    t.runs.transition(first.id, RunStatus.running)
    t.runs.transition(first.id, RunStatus.succeeded)
    assert t.runs.create(blueprint.id, RunAction.plan, enforce_quota=True) is not None


def test_no_quota_row_means_unlimited(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    for i in range(5):
        t.projects.create(f"p{i}", enforce_quota=True)
    assert t.projects.count() == 5


def test_quota_of_another_tenant_does_not_apply(repo, ctx_a, ctx_b):
    repo.for_tenant(ctx_b).quotas.set("projects", 0)
    t = repo.for_tenant(ctx_a)
    t.projects.create("p", enforce_quota=True)
    with pytest.raises(QuotaExceededError):
        repo.for_tenant(ctx_b).projects.create("p", enforce_quota=True)


def test_quota_zero_rejects_the_first_create(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    t.quotas.set("projects", 0)
    with pytest.raises(QuotaExceededError, match="quota projects exceeded"):
        t.projects.create("p", enforce_quota=True)
    assert t.projects.count() == 0
    assert t.projects.create("p").name == "p"


def test_quota_is_not_enforced_unless_requested(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    t.quotas.set("projects", 0)
    assert t.projects.create("p") is not None
