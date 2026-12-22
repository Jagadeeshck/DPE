from __future__ import annotations


def test_stored_version_is_independent_of_caller_objects(repo, ctx_a, env_a) -> None:
    tenant = repo.for_tenant(ctx_a)
    components = [{"type": "streaming", "mode": "managed", "settings": {"broker_nodes": 3}}]
    constraints = {"tags": ["a"]}
    created = tenant.blueprints.create_version(env_a.project_id, env_a.id, components, constraints)
    components[0]["settings"]["broker_nodes"] = 99
    constraints["tags"].append("b")
    created.components[0]["settings"]["broker_nodes"] = 7
    tenant.blueprints.get(created.id).components[0]["settings"].clear()
    tenant.blueprints.versions(env_a.id)[0].constraints.clear()
    stored = tenant.blueprints.get(created.id)
    assert stored.components == [{"type": "streaming", "mode": "managed", "settings": {"broker_nodes": 3}}]
    assert stored.constraints == {"tags": ["a"]}
