"""Preflight compares the cloud's own answer for the credentials with the registered account (fake STS, no AWS)."""
from __future__ import annotations

import json

import pytest

from dpe_providers import default_registry
from dpe_state import ModePolicy
from dpe_store.models import RunStatus
from dpe_worker import (
    ACCOUNT_MISMATCH, SECRET_UNAVAILABLE, AwsAssumeRoleCredentialIssuer, AwsStsIdentityVerifier, IdentityUnavailable,
    IdentityUnsupported, InMemoryJobQueue, PreflightFailure, RetryPolicy, TerraformJobRunner, Worker, job_context,
    read_logs, run_preflight,
)
from aws_world import (
    ACCESS_KEY, ACCOUNT, EXTERNAL_ID, OTHER_ACCOUNT, ROLE_ARN, SECRET_KEY, SENTINEL, SESSION_TOKEN, FakeSts,
    make_assume_role_world,
)
from worker_world import CRED_VALUE, FakeClock, FakeExecutor, FakeIssuer, json_resolver, make_world


class FakeIdentity:
    def __init__(self, account: str | None = None, error: Exception | None = None) -> None:
        self.account, self.error, self.calls = account, error, []

    def caller_account(self, provider_id, env):
        self.calls.append((provider_id, dict(env)))
        if self.error is not None:
            raise self.error
        return self.account


def _job(world):
    queue = InMemoryJobQueue(world.repo, FakeClock().now)
    run = world.new_run()
    queue.enqueue(run.id, world.ctx)
    return queue, queue.claim("w1"), run


def _preflight(world, job, issuer, identity, resolver=None):
    policy = ModePolicy()
    return run_preflight(job, job_context(job), world.repo.for_tenant(job_context(job)), resolver or json_resolver(""),
                         issuer, world.backend_factory(policy), policy, identity)


def _assume_issuer(sts=None):
    return AwsAssumeRoleCredentialIssuer(sts_factory=lambda region: sts or FakeSts())


def _worker(world, issuer, identity, tmp_path):
    clock = FakeClock()
    queue = InMemoryJobQueue(world.repo, clock.now)
    executor = FakeExecutor()
    runner = TerraformJobRunner(world.repo, default_registry(), executor, issuer, world.backend_factory(),
                                ModePolicy(), queue, str(tmp_path), identity_verifier=identity)
    worker = Worker(queue, world.repo, runner, clock=clock.now, heartbeat_interval=3600.0,
                    secrets=json_resolver(EXTERNAL_ID), retry_policy=RetryPolicy(max_attempts=0))
    run = world.new_run()
    queue.enqueue(run.id, world.ctx)
    return worker, executor, run


def test_a_caller_in_another_account_fails_the_run_before_terraform_starts(tmp_path):
    world = make_assume_role_world()
    identity = AwsStsIdentityVerifier(client_factory=lambda env: FakeSts(account=OTHER_ACCOUNT))
    worker, executor, run = _worker(world, _assume_issuer(), identity, tmp_path)
    assert worker.run_once() is True
    failed = world.t.runs.get(run.id)
    assert (failed.status, failed.error) == (RunStatus.failed, ACCOUNT_MISMATCH) and failed.error == "account_mismatch"
    assert executor.specs == []
    dump = json.dumps([r.model_dump(mode="json") for r in read_logs(world.t, run.id)]) + str(failed.error)
    for forbidden in (ACCOUNT, OTHER_ACCOUNT, ACCESS_KEY, SECRET_KEY, SESSION_TOKEN, EXTERNAL_ID, ROLE_ARN):
        assert forbidden not in dump


def test_a_matching_caller_lets_the_run_proceed_and_uses_the_job_credentials(tmp_path):
    world = make_assume_role_world()
    seen: list = []

    def factory(env):
        seen.append(dict(env))
        return FakeSts(account=ACCOUNT)

    sts = FakeSts()
    identity = AwsStsIdentityVerifier(client_factory=factory)
    worker, executor, run = _worker(world, _assume_issuer(sts), identity, tmp_path)
    worker.run_once()
    assert world.t.runs.get(run.id).status == RunStatus.succeeded
    assert [s.argv[1] for s in executor.specs] == ["init", "validate", "plan"]
    assert len(sts.assume_calls) == 1 and sts.assume_calls[0]["RoleSessionName"].endswith(run.id[:12])
    assert len(seen) == 1 and seen[0]["AWS_ACCESS_KEY_ID"] == ACCESS_KEY
    assert executor.specs[0].env["AWS_SESSION_TOKEN"] == SESSION_TOKEN


def test_an_identity_failure_is_secret_unavailable_and_carries_no_provider_text(tmp_path):
    world = make_assume_role_world()
    identity = AwsStsIdentityVerifier(client_factory=lambda env: FakeSts(error=RuntimeError(f"denied {SENTINEL}")))
    worker, executor, run = _worker(world, _assume_issuer(), identity, tmp_path)
    worker.run_once()
    failed = world.t.runs.get(run.id)
    assert (failed.status, failed.error) == (RunStatus.failed, SECRET_UNAVAILABLE)
    assert executor.specs == []
    dump = json.dumps([r.model_dump(mode="json") for r in read_logs(world.t, run.id)])
    assert SENTINEL not in dump and SECRET_KEY not in dump


def test_identity_raising_anything_is_secret_unavailable_non_retryable():
    world = make_world()
    _, job, _ = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, FakeIssuer(), FakeIdentity(error=RuntimeError(f"boom {CRED_VALUE}")))
    assert (caught.value.code, caught.value.retryable) == (SECRET_UNAVAILABLE, False)
    assert CRED_VALUE not in caught.value.message and "boom" not in caught.value.message


def test_json_env_issuer_path_is_checked_too():
    world = make_world()
    _, job, _ = _job(world)
    ok = FakeIdentity(account=world.account.external_id)
    outcome = _preflight(world, job, FakeIssuer(), ok)
    assert outcome.credentials.env == {"FAKE_CRED": CRED_VALUE} and ok.calls == [("aws", {"FAKE_CRED": CRED_VALUE})]
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, FakeIssuer(), FakeIdentity(account=OTHER_ACCOUNT))
    assert (caught.value.code, caught.value.retryable) == (ACCOUNT_MISMATCH, False)
    assert OTHER_ACCOUNT not in caught.value.message and world.account.external_id not in caught.value.message


def test_a_provider_without_an_identity_check_is_skipped():
    world = make_world()
    _, job, _ = _job(world)
    assert _preflight(world, job, FakeIssuer(), FakeIdentity(error=IdentityUnsupported("none"))) is not None
    with pytest.raises(IdentityUnsupported):
        AwsStsIdentityVerifier(client_factory=lambda env: FakeSts()).caller_account("gcp", {})


def test_no_identity_verifier_keeps_todays_behaviour():
    world = make_world()
    _, job, _ = _job(world)
    assert _preflight(world, job, FakeIssuer(), None).account.id == world.account.id


def test_a_role_in_another_account_is_account_mismatch_before_any_sts_call():
    world = make_assume_role_world({"role_arn": f"arn:aws:iam::{OTHER_ACCOUNT}:role/dpe-deployer"})
    _, job, _ = _job(world)
    sts = FakeSts()
    identity = FakeIdentity(account=ACCOUNT)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, _assume_issuer(sts), identity, json_resolver(EXTERNAL_ID))
    assert (caught.value.code, caught.value.retryable) == (ACCOUNT_MISMATCH, False)
    assert sts.assume_calls == [] and identity.calls == [] and OTHER_ACCOUNT not in caught.value.message


def test_the_verifier_reports_a_fixed_message_for_any_client_failure():
    verifier = AwsStsIdentityVerifier(client_factory=lambda env: FakeSts(error=RuntimeError(SENTINEL)))
    with pytest.raises(IdentityUnavailable) as caught:
        verifier.caller_account("aws", {"AWS_ACCESS_KEY_ID": "x"})
    assert SENTINEL not in str(caught.value) and caught.value.__cause__ is None and caught.value.__suppress_context__


def test_the_default_verifier_without_boto3_is_unavailable(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(IdentityUnavailable):
        AwsStsIdentityVerifier().caller_account("aws", {"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b"})
