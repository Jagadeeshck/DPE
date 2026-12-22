"""Pre-run checks and the Terraform job runner, with a fake process executor (no Terraform, no cloud)."""
from __future__ import annotations

import json
import os
import stat

import pytest

from dpe.secrets import SecretResolver
from dpe_providers import default_registry
from dpe_state import ModePolicy
from dpe_store.models import RunStatus
from dpe_worker import (
    ACCOUNT_MISMATCH, SECRET_UNAVAILABLE, STATE_BACKEND_UNAVAILABLE, InMemoryJobQueue, JsonEnvCredentialIssuer,
    PreflightFailure, SecretUnavailableError, TerraformJobRunner, build_commands, job_context, read_logs,
    run_preflight,
)
from worker_world import CRED_VALUE, FakeClock, FakeExecutor, FakeIssuer, json_resolver, make_world


def _job(world, run=None, **kwargs):
    run = run or world.new_run()
    queue = InMemoryJobQueue(world.repo, FakeClock().now)
    queue.enqueue(run.id, world.ctx, **kwargs)
    return queue, queue.claim("w1")


def _runner(world, queue, executor, tmp_path, issuer=None, policy=None):
    return TerraformJobRunner(world.repo, default_registry(), executor, issuer or FakeIssuer(),
                              world.backend_factory(policy), policy or ModePolicy(), queue, str(tmp_path))


def _preflight(world, job, issuer=None, policy=None):
    policy = policy or ModePolicy()
    return run_preflight(job, job_context(job), world.repo.for_tenant(job_context(job)), SecretResolver(),
                         issuer or FakeIssuer(), world.backend_factory(policy), policy)


def test_preflight_accepts_a_bound_active_setup_and_leaves_no_lock():
    world = make_world()
    _, job = _job(world)
    outcome = _preflight(world, job)
    assert outcome.account.id == world.account.id and outcome.render_ctx.state_bucket == "tenant-state"
    assert world.storage.held == set() and world.storage.lock_calls == 1


@pytest.mark.parametrize("backend", ["pending", "failed", None])
def test_backend_not_active_or_missing_is_state_backend_unavailable(backend):
    world = make_world(backend=backend)
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job)
    assert (caught.value.code, caught.value.retryable) == (STATE_BACKEND_UNAVAILABLE, False)
    assert world.storage.lock_calls == 0


def test_run_account_other_than_the_environment_account_is_account_mismatch():
    world = make_world()
    _, job = _job(world, account_id="00000000-0000-4000-8000-0000000000ff")
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job)
    assert (caught.value.code, caught.value.retryable) == (ACCOUNT_MISMATCH, False)


def test_inactive_account_is_account_mismatch():
    world = make_world(account_active=False)
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job)
    assert caught.value.code == ACCOUNT_MISMATCH


def test_credentials_for_another_account_are_account_mismatch():
    world = make_world()
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, issuer=FakeIssuer(account_id="other-account"))
    assert caught.value.code == ACCOUNT_MISMATCH


def test_unresolvable_credentials_are_secret_unavailable_and_name_only():
    world = make_world()
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, issuer=FakeIssuer(error=SecretUnavailableError("tenant-role")))
    assert (caught.value.code, caught.value.retryable) == (SECRET_UNAVAILABLE, False)
    assert "tenant-role" in caught.value.message


def test_issuer_with_unexpected_error_reports_type_only():
    world = make_world()
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job, issuer=FakeIssuer(error=RuntimeError(f"boom {CRED_VALUE}")))
    assert caught.value.code == SECRET_UNAVAILABLE and CRED_VALUE not in caught.value.message


def test_held_lock_and_unreachable_backend_are_retryable():
    world = make_world()
    _, job = _job(world)
    held = _preflight(world, job).render_ctx
    world.storage.held.add(f"tenants/{world.ctx.tenant_id}/projects/{world.project_id}/envs/{held.environment_id}")
    with pytest.raises(PreflightFailure) as locked:
        _preflight(world, job)
    assert (locked.value.code, locked.value.retryable) == (STATE_BACKEND_UNAVAILABLE, True)
    world.storage.held.clear()
    world.storage.unreachable = True
    with pytest.raises(PreflightFailure) as down:
        _preflight(world, job)
    assert (down.value.code, down.value.retryable) == (STATE_BACKEND_UNAVAILABLE, True)


def test_platform_managed_outside_dev_or_poc_is_refused_non_retryable():
    from dpe_store.models import StateBackendStrategy
    world = make_world(strategy=StateBackendStrategy.platform_managed)
    _, job = _job(world)
    with pytest.raises(PreflightFailure) as caught:
        _preflight(world, job)
    assert (caught.value.code, caught.value.retryable) == (STATE_BACKEND_UNAVAILABLE, False)
    assert _preflight(world, job, policy=ModePolicy(dev_mode=True)).backend_record.strategy.value == "platform_managed"


def test_rejected_run_starts_no_process_and_logs_the_code(tmp_path):
    world = make_world(backend="failed")
    queue, job = _job(world)
    executor = FakeExecutor()
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert (result.ok, result.error_code, result.retryable) == (False, STATE_BACKEND_UNAVAILABLE, False)
    assert executor.specs == []
    logs = read_logs(world.t, job.run_id)
    assert logs[-1].level == "error" and logs[-1].fields["code"] == STATE_BACKEND_UNAVAILABLE


def test_plan_runs_init_validate_plan_with_only_flags_and_credentials_in_the_environment(tmp_path):
    world = make_world()
    queue, job = _job(world)
    executor = FakeExecutor()
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert result.ok
    assert [s.argv[1] for s in executor.specs] == ["init", "validate", "plan"]
    for spec in executor.specs:
        assert dict(spec.env) == {"TF_IN_AUTOMATION": "1", "TF_INPUT": "0", "FAKE_CRED": CRED_VALUE}
        assert spec.cwd.startswith(str(tmp_path / world.ctx.tenant_id / world.project_id / world.environment_id))
    assert not any(CRED_VALUE in line.message or CRED_VALUE in json.dumps(line.fields)
                   for line in read_logs(world.t, job.run_id))
    assert os.listdir(tmp_path / world.ctx.tenant_id / world.project_id / world.environment_id) == []


def test_work_dir_holds_tfvars_and_backend_files_with_private_mode(tmp_path):
    world = make_world()
    queue, job = _job(world)
    seen = {}

    class Inspecting(FakeExecutor):
        def run(self, spec, on_line, cancel_check):
            if spec.argv[1] == "init":
                seen["tfvars"] = json.load(open(os.path.join(spec.cwd, "terraform.auto.tfvars.json")))
                seen["backend"] = json.load(open(os.path.join(spec.cwd, "backend.tf.json")))
                root = spec.cwd.split("/terraform/")[0]
                seen["mode"] = stat.S_IMODE(os.stat(root).st_mode)
            return super().run(spec, on_line, cancel_check)

    _runner(world, queue, Inspecting(), tmp_path).run(job, job_context(job), SecretResolver())
    assert seen["tfvars"]["dpe_tenant"] == world.ctx.tenant_id
    s3 = seen["backend"]["terraform"]["backend"]["s3"]
    assert s3["bucket"] == "tenant-state" and s3["key"].startswith(f"tenants/{world.ctx.tenant_id}/projects/")
    assert seen["mode"] == 0o700


def test_apply_collects_outputs_and_masks_sensitive_ones(tmp_path):
    from dpe_store.models import RunAction
    world = make_world()
    queue, job = _job(world, run=world.new_run(RunAction.apply))
    raw = {"bucket": {"sensitive": False, "value": "orders"}, "db_password": {"sensitive": True, "value": "x"}}
    executor = FakeExecutor({"output": (0, [json.dumps(raw)])})
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert [s.argv[1] for s in executor.specs] == ["init", "validate", "apply", "output"]
    assert result.ok and result.outputs == {"bucket": "orders", "db_password": "[REDACTED]"}


@pytest.mark.parametrize("step, lines, retryable, code", [
    ("plan", ["Error: Throttling: Rate exceeded"], True, "terraform_failed"),
    ("plan", ["Error acquiring the state lock"], True, "terraform_failed"),
    ("plan", ["Error: invalid reference"], False, "terraform_failed"),
    ("validate", ["Error: Missing required argument"], False, "validation_failed"),
    ("validate", ["connection reset by peer"], False, "validation_failed"),
])
def test_failed_step_classification(tmp_path, step, lines, retryable, code):
    world = make_world()
    queue, job = _job(world)
    executor = FakeExecutor({step: (1, lines)})
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert (result.ok, result.error_code, result.retryable) == (False, code, retryable)


@pytest.mark.parametrize("action, step, started", [
    ("plan", "init", False), ("plan", "plan", False), ("apply", "init", False), ("apply", "apply", True),
    ("destroy", "init", False), ("destroy", "destroy", True),
])
def test_change_started_marks_only_failures_of_the_apply_or_destroy_step(tmp_path, action, step, started):
    from dpe_store.models import RunAction
    world = make_world()
    queue, job = _job(world, run=world.new_run(RunAction(action)))
    executor = FakeExecutor({step: (1, ["Error: Throttling: Rate exceeded"])})
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert (result.ok, result.retryable, result.change_started) == (False, True, started)


def test_a_bare_terraform_name_is_resolved_to_an_absolute_path_that_needs_no_path_variable(tmp_path):
    world = make_world()
    queue, _ = _job(world)
    tool = tmp_path / "bin" / "terraform"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    old = os.environ["PATH"]
    os.environ["PATH"] = str(tool.parent) + os.pathsep + old
    try:
        runner = TerraformJobRunner(world.repo, default_registry(), FakeExecutor(), FakeIssuer(),
                                    world.backend_factory(None), ModePolicy(), queue, str(tmp_path / "w"))
    finally:
        os.environ["PATH"] = old
    assert runner._terraform_bin == str(tool)
    import subprocess
    assert subprocess.run([runner._terraform_bin], env={"A": "1"}).returncode == 0


def test_cancel_during_a_step_ends_the_run_as_cancelled_result(tmp_path):
    world = make_world()
    queue, job = _job(world)
    executor = FakeExecutor()
    executor.cancel_after = "plan"
    result = _runner(world, queue, executor, tmp_path).run(job, job_context(job), SecretResolver())
    assert result.cancelled and not result.ok


def test_refresh_only_never_yields_apply_or_destroy():
    for action in ("plan", "apply", "destroy"):
        steps = build_commands(action, refresh_only=True)
        assert [name for name, _ in steps] == ["init", "validate", "plan"]
        assert "-refresh-only" in steps[-1][1]
        assert not any(arg in ("apply", "destroy", "-auto-approve") for _, args in steps for arg in args)
    assert "-auto-approve" in build_commands("apply")[-1][1]
    with pytest.raises(ValueError):
        build_commands("import")


def test_json_env_issuer_returns_env_and_never_echoes_values():
    world = make_world()
    ctx = world.ctx
    issuer = JsonEnvCredentialIssuer()
    creds = issuer.issue(world.t, world.account, json_resolver({"AWS_ROLE": "x-role-1234"}), ctx)
    assert dict(creds.env) == {"AWS_ROLE": "x-role-1234"} and creds.account_id == world.account.id
    assert "x-role-1234" not in repr(creds)
    for bad in ('["a"]', "not json", {"TF_CLI_ARGS": "-destroy"}, {"PATH": "/tmp"}, {"A": 1}, {"1BAD": "v"}):
        with pytest.raises(SecretUnavailableError) as caught:
            issuer.issue(world.t, world.account, json_resolver(bad), ctx)
        assert caught.value.reference_name == "tenant-role" and "tenant-role" in str(caught.value)


def test_json_env_issuer_resolver_failure_is_reported_by_name_only():
    world = make_world()
    with pytest.raises(SecretUnavailableError) as caught:
        JsonEnvCredentialIssuer().issue(world.t, world.account, SecretResolver(), world.ctx)
    assert str(caught.value) == "credentials for reference 'tenant-role' could not be resolved"


def test_run_status_is_untouched_by_the_runner(tmp_path):
    world = make_world(backend=None)
    queue, job = _job(world)
    _runner(world, queue, FakeExecutor(), tmp_path).run(job, job_context(job), SecretResolver())
    assert world.t.runs.get(job.run_id).status == RunStatus.queued
