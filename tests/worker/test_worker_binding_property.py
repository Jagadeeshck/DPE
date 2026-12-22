"""Property 30: account and backend binding."""
from __future__ import annotations

import shutil
import tempfile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dpe.secrets import SecretResolver
from dpe_providers import default_registry
from dpe_state import ModePolicy, tenant_is_poc
from dpe_store import ConflictError
from dpe_store.models import StateBackendStrategy
from dpe_worker import (
    ACCOUNT_MISMATCH, STATE_BACKEND_UNAVAILABLE, InMemoryJobQueue, PreflightFailure, TerraformJobRunner, job_context,
    run_preflight,
)
from worker_world import FakeClock, FakeExecutor, FakeIssuer, make_world

OTHER_ACCOUNT = "00000000-0000-4000-8000-0000000000ff"


# Feature: dpe-multitenant-platform, Property 30: Account and backend binding
@settings(max_examples=100, deadline=None)
@given(run_account_matches=st.booleans(),
       backend=st.sampled_from([None, "pending", "failed", "active"]),
       strategy=st.sampled_from([StateBackendStrategy.tenant_account, StateBackendStrategy.platform_managed]),
       dev_mode=st.booleans(), poc=st.booleans(), creds_match=st.booleans())
def test_run_is_accepted_only_for_the_bound_account_an_active_backend_and_matching_credentials(
        run_account_matches, backend, strategy, dev_mode, poc, creds_match):
    world = make_world(backend=backend, poc=poc, strategy=strategy)
    queue = InMemoryJobQueue(world.repo, FakeClock().now)
    run = world.new_run()
    queue.enqueue(run.id, world.ctx, account_id=None if run_account_matches else OTHER_ACCOUNT)
    job = queue.claim("w1")
    ctx = job_context(job)
    tenant_repo = world.repo.for_tenant(ctx)
    policy = ModePolicy(dev_mode=dev_mode, poc_lookup=lambda t: tenant_is_poc(world.repo.platform.tenants.get(t)))
    issuer = FakeIssuer(account_id=None if creds_match else OTHER_ACCOUNT)

    mode_ok = strategy != StateBackendStrategy.platform_managed or dev_mode or poc
    backend_ok = backend == "active" and mode_ok
    expected_code = (None if run_account_matches and backend_ok and creds_match else
                     ACCOUNT_MISMATCH if not run_account_matches else
                     STATE_BACKEND_UNAVAILABLE if not backend_ok else ACCOUNT_MISMATCH)

    try:
        run_preflight(job, ctx, tenant_repo, SecretResolver(), issuer, world.backend_factory(policy), policy)
        code = None
    except PreflightFailure as failure:
        code = failure.code
    assert code == expected_code

    # The whole run path starts no process on a rejection.
    work_root = tempfile.mkdtemp()
    try:
        executor = FakeExecutor()
        runner = TerraformJobRunner(world.repo, default_registry(), executor, issuer, world.backend_factory(policy),
                                    policy, queue, work_root)
        result = runner.run(job, ctx, SecretResolver())
    finally:
        shutil.rmtree(work_root, ignore_errors=True)
    assert result.ok == (expected_code is None)
    assert result.error_code == expected_code
    assert (executor.specs == []) == (expected_code is not None)

    # An environment has at most one backend.
    if backend is not None:
        with pytest.raises(ConflictError):
            tenant_repo.state_backends.create(world.environment_id, StateBackendStrategy.tenant_account, {})
