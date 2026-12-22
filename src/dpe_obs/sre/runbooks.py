"""Runbook catalog. Ids match the ``runbook:`` entries in ``monitors/default.yaml``."""

from __future__ import annotations
from typing import Iterable
from dpe_obs.sre.models import Runbook


def default_runbooks() -> list[Runbook]:
    return [
        Runbook(
            id="lag-high",
            title="Consumer lag high",
            cause_kinds=["throughput"],
            action="scale_consumers",
            params={"step": 1},
            preconditions=["consumer group exists", "consumer lag above threshold"],
            verification=["consumer lag decreasing after 10 minutes"],
            risk="low",
        ),
        Runbook(
            id="job-failures",
            title="Data job failures",
            cause_kinds=["errors"],
            action="retry_failed_jobs",
            params={"max_retries": 1},
            preconditions=["failed job runs exist"],
            verification=["retried jobs succeeded"],
            risk="low",
        ),
        Runbook(
            id="search-cluster-not-green",
            title="Search cluster not green",
            cause_kinds=["capacity"],
            action="reallocate_shards",
            params={},
            preconditions=["cluster status yellow or red"],
            verification=["cluster status green"],
            risk="low",
        ),
        Runbook(
            id="database-down",
            title="Database down",
            cause_kinds=["unknown"],
            kind="blueprint_patch",
            action="restore_database_capacity",
            params={},
            preconditions=["database health check failing"],
            verification=["database health check passing"],
            risk="high",
        ),
    ]


class RunbookCatalog:
    """Default runbooks plus any tenant-specific ones. A tenant runbook with a default's id replaces it."""

    def __init__(self, extra: Iterable[Runbook] = ()) -> None:
        self._by_id = {r.id: r for r in default_runbooks()}
        self._by_id.update({r.id: r for r in extra})

    def get(self, runbook_id: str) -> Runbook | None:
        return self._by_id.get(runbook_id)

    def for_cause(self, cause_kind: str) -> Runbook | None:
        for runbook in self._by_id.values():
            if cause_kind in runbook.cause_kinds:
                return runbook
        return None

    def list(self) -> list[Runbook]:
        return list(self._by_id.values())
