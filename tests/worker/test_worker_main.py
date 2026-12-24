"""``python -m dpe_worker``: settings, wiring with fakes, ``--once``, signals and the missing-database exit."""
from __future__ import annotations
import os
import signal
import stat
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from aws_world import EXTERNAL_ID, FakeSts, make_assume_role_world
from dpe.secrets import SecretBackendUnavailable, SecretScopeError
from dpe_store.models import RunStatus, SecretRef, StateBackendStatus
from dpe_worker import InMemoryJobQueue, JobStatus
from dpe_worker.__main__ import WorkerParts, _stop_on_signals, build_worker, main
from dpe_worker.settings import MissingSettingError, SettingsError, WorkerSettings

SRC = str(Path(__file__).resolve().parents[2] / "src")
READER_ROLE = "arn:aws:iam::333333333333:role/dpe-secrets-reader"
URL = "postgresql://dpe:placeholder-password@db.example.invalid/dpe"


class SecretsClient:
    def get_secret_value(self, SecretId):
        return {"SecretString": EXTERNAL_ID}


class Storage:
    """DynamoDB fake for the pre-run lock probe: no Terraform lock is held."""

    def get_item(self, **kwargs):
        return {}

    def put_item(self, **kwargs):
        return None

    def delete_item(self, **kwargs):
        return None


class StateStorage(Storage):
    """S3 and DynamoDB fake that passes every state-backend check."""
    def head_bucket(self, **kwargs):
        return {}
    def put_object(self, **kwargs):
        return {}
    def get_object(self, **kwargs):
        return {"Body": SimpleNamespace(read=lambda: b"dpe-verify")}
    def delete_object(self, **kwargs):
        return {}
    def get_bucket_encryption(self, **kwargs):
        return {"ServerSideEncryptionConfiguration": {"Rules": [{}]}}
    def describe_table(self, **kwargs):
        return {"Table": {"TableStatus": "ACTIVE"}}


def _terraform(tmp_path) -> str:
    path = tmp_path / "terraform"
    path.write_text(f"#!{sys.executable}\nimport sys\nprint('ran', sys.argv[1])\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def _parts(world, tmp_path, sts=None, storage=Storage, reader_sts=None, reader_role=READER_ROLE) -> WorkerParts:
    settings = WorkerSettings(database_url=URL, work_root=str(tmp_path / "work"), terraform_bin=_terraform(tmp_path),
                              aws_secrets_reader_role_arn=reader_role)
    sts = sts or FakeSts()
    reader_sts = reader_sts or FakeSts()
    return build_worker(
        settings, world.repo, InMemoryJobQueue(world.repo), sts_factory=lambda region: sts,
        identity_client_factory=lambda env: sts, storage_client_factory=lambda service, env, region: storage(),
        secrets_client_factory=lambda credentials: SecretsClient(), secrets_sts_factory=lambda region: reader_sts)


# ---- settings ---------------------------------------------------------------------------------------------
def test_settings_defaults() -> None:
    settings = WorkerSettings.from_env({"DPE_DATABASE_URL": URL})
    assert (settings.work_root, settings.terraform_bin, settings.terraform_root) == ("/work", "terraform", None)
    assert (settings.aws_session_seconds, settings.poll_seconds, settings.verify_interval_seconds) == (3600, 1.0, 10.0)
    assert (settings.dev_mode, settings.run_scheduled, settings.worker_id, settings.aws_secrets_region) == (
        False, False, None, None)


def test_settings_read_every_variable() -> None:
    settings = WorkerSettings.from_env({
        "DPE_DATABASE_URL": URL, "DPE_DEV_MODE": "true", "DPE_WORK_ROOT": "/var/work", "DPE_TERRAFORM_BIN": "/bin/tf",
        "DPE_TERRAFORM_ROOT": "/opt/dpe", "AWS_REGION": "us-east-1", "DPE_AWS_SESSION_SECONDS": "1800",
        "DPE_WORKER_ID": "worker-1", "DPE_WORKER_POLL_SECONDS": "0.5", "DPE_VERIFY_INTERVAL_SECONDS": "30",
        "DPE_WORKER_RUN_SCHEDULED": "true"})
    assert (settings.dev_mode, settings.work_root, settings.terraform_bin, settings.terraform_root) == (
        True, "/var/work", "/bin/tf", "/opt/dpe")
    assert (settings.aws_secrets_region, settings.aws_session_seconds, settings.worker_id) == (
        "us-east-1", 1800, "worker-1")
    assert (settings.poll_seconds, settings.verify_interval_seconds, settings.run_scheduled) == (0.5, 30.0, True)
    assert WorkerSettings.from_env({"DPE_DATABASE_URL": URL, "AWS_REGION": "us-east-1",
                                    "DPE_AWS_SECRETS_REGION": "eu-west-1"}).aws_secrets_region == "eu-west-1"


@pytest.mark.parametrize("name, value", [
    ("DPE_AWS_SESSION_SECONDS", "899"), ("DPE_AWS_SESSION_SECONDS", "43201"), ("DPE_AWS_SESSION_SECONDS", "abc"),
    ("DPE_AWS_SESSION_SECONDS", "1000.5"), ("DPE_WORKER_POLL_SECONDS", "0"), ("DPE_WORKER_POLL_SECONDS", "nan"),
    ("DPE_VERIFY_INTERVAL_SECONDS", "-1"), ("DPE_WORKER_RUN_SCHEDULED", "2"),
    ("DPE_WORK_ROOT", "relative/path"), ("DPE_WORK_ROOT", "/work/../etc"), ("DPE_AWS_SECRETS_REGION", "mars"),
    ("DPE_WORKER_ID", "bad id!"),
])
def test_invalid_value_names_the_variable_and_never_the_value(name: str, value: str) -> None:
    with pytest.raises(SettingsError) as raised:
        WorkerSettings.from_env({"DPE_DATABASE_URL": URL, name: value})
    assert raised.value.variable == name and name in str(raised.value)
    assert value not in str(raised.value) and "placeholder-password" not in str(raised.value)


def test_database_url_is_required_and_never_printed() -> None:
    for env in ({}, {"DPE_DATABASE_URL": "  "}):
        with pytest.raises(MissingSettingError):
            WorkerSettings.from_env(env)
    assert "placeholder-password" not in repr(WorkerSettings.from_env({"DPE_DATABASE_URL": URL}))


# ---- wiring -----------------------------------------------------------------------------------------------
def test_build_worker_runs_one_job_to_success_with_fakes(tmp_path) -> None:
    world = make_assume_role_world()
    parts = _parts(world, tmp_path)
    run = world.new_run()
    job = parts.queue.enqueue(run.id, world.ctx)
    assert parts.worker.run_once() is True
    assert world.t.runs.get(run.id).status == RunStatus.succeeded
    assert parts.queue.get(job.id).status == JobStatus.succeeded
    messages = [line.message for line in world.t.run_logs.list(run.id)]
    assert "ran plan" in messages


def test_state_backend_verification_assumes_the_role_once_for_all_storage_checks(tmp_path) -> None:
    world = make_assume_role_world()
    world.t.state_backends.set_status(world.backend.id, StateBackendStatus.pending)
    sts = FakeSts()
    parts = _parts(world, tmp_path, sts, StateStorage)
    parts.verification.tick()
    assert world.t.state_backends.get(world.backend.id).status == StateBackendStatus.active
    assert len(sts.assume_calls) == 1
    # the storage-check session names the tenant and the verified account, so CloudTrail can trace it
    assert sts.assume_calls[0]["RoleSessionName"] == (
        f"dpe-verify-{world.ctx.tenant_id[:12]}-{world.account.id[:12]}")


def test_resolver_refuses_a_secret_name_outside_the_tenant_namespace(tmp_path) -> None:
    world = make_assume_role_world()
    parts = _parts(world, tmp_path)
    tenant = world.ctx.tenant_id
    own = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{tenant}/ext-id", scope=tenant)
    foreign = SecretRef(backend="aws-secretsmanager", name="dpe/tenants/other-tenant/ext-id", scope=tenant)
    assert parts.resolver.resolve(own, tenant).reveal() == EXTERNAL_ID
    with pytest.raises(SecretScopeError):
        parts.resolver.resolve(foreign, tenant)


def test_secrets_are_read_through_the_reader_role_with_the_context_tenant_as_session_tag(tmp_path) -> None:
    world = make_assume_role_world()
    reader_sts = FakeSts()
    parts = _parts(world, tmp_path, reader_sts=reader_sts)
    tenant = world.ctx.tenant_id
    own = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{tenant}/ext-id", scope=tenant)
    parts.resolver.resolve(own, tenant)
    assert [(c["RoleArn"], c["Tags"]) for c in reader_sts.assume_calls] == [
        (READER_ROLE, [{"Key": "dpe_tenant", "Value": tenant}])]


def test_cloud_secrets_are_refused_without_a_reader_role_outside_dev_mode(tmp_path) -> None:
    world = make_assume_role_world()
    parts = _parts(world, tmp_path, reader_role=None)
    tenant = world.ctx.tenant_id
    own = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{tenant}/ext-id", scope=tenant)
    with pytest.raises(SecretBackendUnavailable):
        parts.resolver.resolve(own, tenant)


def test_reader_role_setting_is_read_and_validated() -> None:
    assert WorkerSettings.from_env({"DPE_DATABASE_URL": URL}).aws_secrets_reader_role_arn is None
    assert WorkerSettings.from_env({"DPE_DATABASE_URL": URL, "DPE_AWS_SECRETS_READER_ROLE_ARN": READER_ROLE}
                                   ).aws_secrets_reader_role_arn == READER_ROLE
    with pytest.raises(SettingsError) as raised:
        WorkerSettings.from_env({"DPE_DATABASE_URL": URL, "DPE_AWS_SECRETS_READER_ROLE_ARN": "not-an-arn"})
    assert raised.value.variable == "DPE_AWS_SECRETS_READER_ROLE_ARN"


def test_once_runs_a_verification_tick_and_drains_the_queue(tmp_path) -> None:
    world = make_assume_role_world()
    parts = _parts(world, tmp_path)
    run = world.new_run()
    parts.queue.enqueue(run.id, world.ctx)
    code = main(["--once"], env={"DPE_DATABASE_URL": URL}, build=lambda settings: parts)
    assert code == 0 and world.t.runs.get(run.id).status == RunStatus.succeeded
    assert parts.worker.run_once() is False


def test_sigterm_sets_the_stop_event_and_the_handlers_are_restored() -> None:
    before = signal.getsignal(signal.SIGTERM)
    stop = threading.Event()
    restore = _stop_on_signals(stop)
    os.kill(os.getpid(), signal.SIGTERM)
    assert stop.wait(5)
    restore()
    assert signal.getsignal(signal.SIGTERM) == before


def test_main_loops_until_sigterm() -> None:
    seen = {}

    class Loop:
        def run_forever(self, stop: threading.Event) -> None:
            os.kill(os.getpid(), signal.SIGTERM)
            seen["stopped"] = stop.wait(5)

    parts = SimpleNamespace(worker=Loop(), verification=None, repository=None)
    assert main([], env={"DPE_DATABASE_URL": URL}, build=lambda settings: parts) == 0
    assert seen == {"stopped": True}


def test_main_exits_2_with_the_variable_name_only(capsys) -> None:
    assert main([], env={}) == 2
    assert capsys.readouterr().err == "dpe_worker: DPE_DATABASE_URL is required\n"
    assert main([], env={"DPE_DATABASE_URL": URL, "DPE_AWS_SESSION_SECONDS": "5"}) == 2
    err = capsys.readouterr().err
    assert err == "dpe_worker: invalid setting DPE_AWS_SESSION_SECONDS\n" and "placeholder-password" not in err


def test_module_exits_2_without_a_database_url_and_prints_no_environment() -> None:
    env = {"PYTHONPATH": SRC, "DPE_CANARY": "canary-value-should-never-print"}
    done = subprocess.run([sys.executable, "-m", "dpe_worker"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2
    assert done.stderr == "dpe_worker: DPE_DATABASE_URL is required\n" and done.stdout == ""
    assert "canary-value-should-never-print" not in done.stderr + done.stdout


def test_unknown_dev_mode_value_means_false_and_does_not_raise() -> None:
    settings = WorkerSettings.from_env({"DPE_DATABASE_URL": URL, "DPE_DEV_MODE": "maybe"})
    assert settings.dev_mode is False
