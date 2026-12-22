from __future__ import annotations

import copy
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import BACKENDS, PROPERTY_SETTINGS, component_dicts, json_objects, new_ctx, open_repo

# Feature: dpe-multitenant-platform, Property 16: Blueprint versions are append-only

saves = st.lists(
    st.tuples(st.integers(min_value=0, max_value=1), st.lists(component_dicts, max_size=3), json_objects),
    min_size=1, max_size=8,
)


def _scramble(value: Any) -> None:
    """Destroy a nested structure in place, as a careless caller would."""
    if isinstance(value, dict):
        for child in value.values():
            _scramble(child)
        value.clear()
    elif isinstance(value, list):
        for child in value:
            _scramble(child)
        value.clear()


def _check(tenant_repo: Any, env_ids: list[str], saved: list[dict[str, Any]]) -> None:
    for env_id in env_ids:
        mine = [s for s in saved if s["env"] == env_id]
        listed = tenant_repo.blueprints.versions(env_id)
        assert [b.version for b in listed] == list(range(1, len(mine) + 1))
        for expected, listed_bp in zip(mine, listed):
            for read in (tenant_repo.blueprints.get(expected["id"]),
                         tenant_repo.blueprints.get_version(env_id, expected["version"]), listed_bp):
                assert read is not None
                assert read.id == expected["id"] and read.version == expected["version"]
                assert read.components == expected["components"]
                assert read.constraints == expected["constraints"]
        latest = tenant_repo.blueprints.latest(env_id)
        assert (latest.version if latest else 0) == len(mine)


@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(plan=saves)
def test_blueprint_versions_are_append_only(kind: str, plan: list) -> None:
    with open_repo(kind) as repo:
        ctx = new_ctx(repo)
        tenant_repo = repo.for_tenant(ctx)
        project = tenant_repo.projects.create("p")
        env_ids = [tenant_repo.environments.create(project.id, f"env-{i}").id for i in range(2)]
        saved: list[dict[str, Any]] = []
        counts = {env_id: 0 for env_id in env_ids}
        for env_index, components, constraints in plan:
            env_id = env_ids[env_index]
            expected = {"components": copy.deepcopy(components), "constraints": copy.deepcopy(constraints)}
            blueprint = tenant_repo.blueprints.create_version(project.id, env_id, components, constraints)
            assert blueprint is not None
            counts[env_id] += 1
            assert blueprint.version == counts[env_id]
            saved.append({"env": env_id, "id": blueprint.id, "version": blueprint.version, **expected})
            # The caller keeps using and then destroys its own objects: stored versions must not change.
            _scramble(components)
            _scramble(constraints)
            _scramble(blueprint.components)
            _scramble(blueprint.constraints)
            _check(tenant_repo, env_ids, saved)
        # Mutating what the repository handed out must not reach the stored versions either.
        for env_id in env_ids:
            for blueprint in tenant_repo.blueprints.versions(env_id):
                _scramble(blueprint.components)
                _scramble(blueprint.constraints)
            for item in [s for s in saved if s["env"] == env_id]:
                fetched = tenant_repo.blueprints.get(item["id"])
                assert fetched is not None
                _scramble(fetched.components)
        _check(tenant_repo, env_ids, saved)
