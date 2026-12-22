"""Promotion path: which environment must have applied a Blueprint before the next one may."""

from __future__ import annotations
import hashlib
import json
from typing import Any
from dpe_api.governance.models import AppliedBlueprint
from dpe_store.models import RunAction, RunStatus


def blueprint_fingerprint(components: Any, constraints: Any) -> str:
    """sha256 of the canonical JSON of a Blueprint's components and constraints.

    Version counters are per environment, so "the same Blueprint" is decided by content, never by version number.
    Environment-specific overrides (for example sizing) are not supported yet: they would need a parameter overlay.
    """
    canonical = json.dumps(
        {"components": components, "constraints": constraints}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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

    def applied_blueprints(self, environment_id: str) -> tuple[AppliedBlueprint, ...]:
        """Blueprints with a succeeded apply run in the environment, oldest run first."""
        runs = self.repo.runs.list(environment_id=environment_id, status=RunStatus.succeeded)
        applies = sorted((r for r in runs if r.action == RunAction.apply), key=lambda r: (r.created_at, r.id))
        out: list[AppliedBlueprint] = []
        for run in applies:
            blueprint = self.repo.blueprints.get(run.blueprint_id)
            if blueprint is not None:
                out.append(
                    AppliedBlueprint(
                        version=blueprint.version,
                        fingerprint=blueprint_fingerprint(blueprint.components, blueprint.constraints),
                    )
                )
        return tuple(out)

    def is_promotable(self, project_id: str, environment_id: str, blueprint_version: int) -> bool:
        """True when the environment has no predecessor, or the predecessor applied a Blueprint with equal content."""
        predecessor = self.predecessor(project_id, environment_id)
        if predecessor is None:
            return True
        proposed = self.repo.blueprints.get_version(environment_id, blueprint_version)
        if proposed is None:
            return False
        fingerprint = blueprint_fingerprint(proposed.components, proposed.constraints)
        return any(a.fingerprint == fingerprint for a in self.applied_blueprints(predecessor))
