"""Promotion path: which environment must have applied a Blueprint version before the next one may."""

from __future__ import annotations
from typing import Any
from dpe_store.models import RunAction, RunStatus


class PromotionService:
    def __init__(self, tenant_repo: Any) -> None:
        self.repo = tenant_repo

    def predecessor(self, project_id: str, environment_id: str) -> str | None:
        path = self.repo.promotion_paths.get(project_id)
        if path is None or environment_id not in path.ordered_environment_ids:
            return None
        index = path.ordered_environment_ids.index(environment_id)
        return path.ordered_environment_ids[index - 1] if index > 0 else None

    def applied_versions(self, environment_id: str) -> tuple[int, ...]:
        """Blueprint versions with a succeeded apply run in the environment."""
        runs = self.repo.runs.list(environment_id=environment_id, status=RunStatus.succeeded)
        return tuple(sorted({r.blueprint_version for r in runs if r.action == RunAction.apply}))

    def is_promotable(self, project_id: str, environment_id: str, blueprint_version: int) -> bool:
        predecessor = self.predecessor(project_id, environment_id)
        return predecessor is None or blueprint_version in self.applied_versions(predecessor)
