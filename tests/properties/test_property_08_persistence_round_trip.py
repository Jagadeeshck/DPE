"""Property 8: a saved entity loaded by id as the same tenant equals the entity that was saved."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dpe_store.models import (
    ApprovalDecision,
    ApprovalType,
    EnvironmentType,
    RunAction,
    RunStatus,
    SecretRef,
)

from core_support import BACKENDS, PROPERTY_SETTINGS, json_objects, json_values, names, new_ctx, open_repo

# Feature: dpe-multitenant-platform, Property 8: Persistence round trip

label_maps = st.dictionaries(names, names, max_size=3)
components = st.lists(json_objects, max_size=3)
secret_backends = st.sampled_from(["aws-secretsmanager", "gcp-secretmanager", "azure-keyvault", "env"])


@pytest.mark.parametrize("backend", BACKENDS)
@PROPERTY_SETTINGS
@given(name=names, description=names, owner=st.none() | names, labels=label_maps, provider=st.none() | names,
       env_type=st.sampled_from(list(EnvironmentType)), region=st.none() | names, comps=components,
       constraints=json_objects, action=st.sampled_from(list(RunAction)), secret_backend=secret_backends,
       secret_name=names, metadata=label_maps, run_error=names, run_outputs=json_objects,
       approval_type=st.sampled_from(list(ApprovalType)), decision=st.sampled_from(
           [ApprovalDecision.approved, ApprovalDecision.rejected]), comment=names, extra=json_values)
def test_saved_entities_load_back_equal(backend, name, description, owner, labels, provider, env_type, region, comps,
                                        constraints, action, secret_backend, secret_name, metadata, run_error,
                                        run_outputs, approval_type, decision, comment, extra):
    with open_repo(backend) as repo:
        ctx = new_ctx(repo)
        t = repo.for_tenant(ctx)

        ws = t.workspaces.create(name, description, owner)
        project = t.projects.create(name, description, ws.id, provider, labels)
        env = t.environments.create(project.id, name, env_type, region)
        blueprint = t.blueprints.create_version(project.id, env.id, comps, {**constraints, "extra": extra})
        run = t.runs.create(blueprint.id, action)
        approval = t.approvals.create(run.id, approval_type)
        secret_ref = SecretRef(backend=secret_backend, name=secret_name, scope=ctx.tenant_id)
        connection = t.connections.create("aws", name, secret_ref, metadata)

        for created, getter, lister in (
                (ws, t.workspaces.get, t.workspaces.list), (project, t.projects.get, t.projects.list),
                (env, t.environments.get, t.environments.list), (run, t.runs.get, t.runs.list),
                (approval, t.approvals.get, t.approvals.list), (connection, t.connections.get, t.connections.list)):
            assert getter(created.id) == created
            assert [r for r in lister() if r.id == created.id] == [created]
        assert t.blueprints.get(blueprint.id) == blueprint
        assert t.blueprints.get_version(env.id, blueprint.version) == blueprint
        assert t.blueprints.latest(env.id) == blueprint and t.blueprints.versions(env.id) == [blueprint]

        # Records changed after creation load back equal to what the changing call returned.
        running = t.runs.transition(run.id, RunStatus.running)
        assert t.runs.get(run.id) == running
        finished = t.runs.transition(run.id, RunStatus.succeeded, error=run_error, outputs=run_outputs)
        assert t.runs.get(run.id) == finished and finished.outputs == run_outputs and finished.error == run_error
        decided = t.approvals.decide(approval.id, decision, comment)
        assert t.approvals.get(approval.id) == decided and decided.comment == comment
        assert t.workspaces.get(ws.id) == ws and t.connections.get(connection.id) == connection
