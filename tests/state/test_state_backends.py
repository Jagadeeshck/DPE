from __future__ import annotations

from pathlib import Path

import pytest

from dpe_providers import default_registry
from dpe_state import (
    BackendDeps, BackendUnreachableError, InvalidBackendConfigError, LockUnavailableError, ModePolicy,
    PlatformManagedBackend, StateBackendError, StrategyNotAllowedError, TenantAccountBackend, TfcWorkspaceBackend,
    bootstrap_reference, build_backend, state_key, validate_backend_config,
)
from dpe_store.models import StateBackendStrategy as S
from state_fakes import FakePlatformStore, FakeStorageClient, FakeTfcClient, make_setup

REPO_ROOT = Path(__file__).resolve().parents[2]
AWS_CONFIG = {"bucket": "tf-state-example", "lock_table": "tf-lock-example"}
NO_SECRET = object()


def _tenant_backend(setup, client, config=None):
    record = setup.backend(S.tenant_account, config or AWS_CONFIG)
    return record, TenantAccountBackend(record, setup.account, client, default_registry())


def test_tenant_account_verify_reports_each_check_separately() -> None:
    setup = make_setup()
    _, backend = _tenant_backend(setup, FakeStorageClient(lock=False))
    check = backend.verify(setup.account, resolver=None)
    assert (check.access.ok, check.lock.ok, check.encryption.ok) == (True, False, True)
    assert not check.passed and check.lock.message


def test_tenant_account_verify_passes_when_all_pass() -> None:
    setup = make_setup()
    _, backend = _tenant_backend(setup, FakeStorageClient())
    assert backend.verify(setup.account, resolver=None).passed


def test_client_exception_becomes_failed_check_without_leaking_a_secret() -> None:
    setup = make_setup()
    leak = "hunter2-not-a-real-secret"
    client = FakeStorageClient(access=RuntimeError(f"denied password={leak}"))
    _, backend = _tenant_backend(setup, client)
    check = backend.verify(setup.account, resolver=None)
    assert not check.access.ok and check.lock.ok and check.encryption.ok
    assert leak not in check.access.message and "RuntimeError" in check.access.message


def test_verify_with_another_account_fails_every_check_without_calling_the_client() -> None:
    setup = make_setup()
    other = make_setup(external_id="222222222222")
    client = FakeStorageClient()
    _, backend = _tenant_backend(setup, client)
    check = backend.verify(other.account, resolver=None)
    assert not check.access.ok and not check.lock.ok and not check.encryption.ok and client.calls == []


def test_tenant_account_init_config_is_the_aws_s3_block() -> None:
    setup = make_setup()
    _, backend = _tenant_backend(setup, FakeStorageClient())
    ctx = setup.render_ctx()
    block = backend.init_config(ctx)
    assert block == {
        "backend": "s3", "bucket": "tf-state-example", "encrypt": True, "region": "eu-west-1",
        "dynamodb_table": "tf-lock-example", "key": state_key(ctx.tenant_id, ctx.project_id, ctx.environment_id),
    }


def test_tenant_account_init_config_for_gcp_and_azure() -> None:
    gcp = make_setup("gcp", "proj-example")
    _, backend = _tenant_backend(gcp, FakeStorageClient(), {"bucket": "gcs-state-example"})
    block = backend.init_config(gcp.render_ctx())
    assert block["backend"] == "gcs" and block["bucket"] == "gcs-state-example"
    assert block["prefix"].startswith("tenants/")
    azure = make_setup("azure", "sub-example")
    _, backend = _tenant_backend(azure, FakeStorageClient(), {"bucket": "stateacct", "lock_table": "tfstate"})
    block = backend.init_config(azure.render_ctx())
    assert block["backend"] == "azurerm" and block["storage_account_name"] == "stateacct"
    assert block["container_name"] == "tfstate"


def test_context_of_another_tenant_or_environment_is_refused() -> None:
    setup, other = make_setup(), make_setup()
    _, backend = _tenant_backend(setup, FakeStorageClient())
    with pytest.raises(StateBackendError):
        backend.init_config(other.render_ctx())
    with pytest.raises(StateBackendError):
        backend.acquire_lock(other.render_ctx())


def test_lock_contention_and_release() -> None:
    setup = make_setup()
    client = FakeStorageClient()
    _, backend = _tenant_backend(setup, client)
    ctx = setup.render_ctx()
    handle = backend.acquire_lock(ctx)
    assert handle.state_key == state_key(ctx.tenant_id, ctx.project_id, ctx.environment_id)
    with pytest.raises(LockUnavailableError):
        backend.acquire_lock(ctx)
    backend.release_lock(handle)
    assert backend.acquire_lock(ctx).state_key == handle.state_key


def test_unexpected_lock_failure_is_backend_unreachable_and_redacted() -> None:
    setup = make_setup()
    leak = "hunter2-not-a-real-secret"
    _, backend = _tenant_backend(setup, FakeStorageClient(acquire_error=ConnectionError(f"token={leak}")))
    with pytest.raises(BackendUnreachableError) as exc:
        backend.acquire_lock(setup.render_ctx())
    assert leak not in str(exc.value)


def test_tfc_workspace_backend() -> None:
    setup = make_setup()
    record = setup.backend(S.tfc_workspace, {"organization": "acme", "workspace": "ws-orders"})
    client = FakeTfcClient(encryption=False)
    backend = TfcWorkspaceBackend(record, client)
    check = backend.verify(setup.account, resolver=None)
    assert (check.access.ok, check.lock.ok, check.encryption.ok) == (True, True, False)
    assert backend.init_config(setup.render_ctx()) == {"backend": "remote", "organization": "acme",
                                                       "workspace": "ws-orders"}
    handle = backend.acquire_lock(setup.render_ctx())
    with pytest.raises(LockUnavailableError):
        backend.acquire_lock(setup.render_ctx())
    backend.release_lock(handle)


def test_platform_managed_backend_requires_dev_mode_or_poc() -> None:
    setup = make_setup()
    record = setup.backend(S.platform_managed)
    with pytest.raises(StrategyNotAllowedError):
        PlatformManagedBackend(record, FakePlatformStore(), ModePolicy())
    backend = PlatformManagedBackend(record, FakePlatformStore(), ModePolicy(dev_mode=True))
    assert backend.verify(setup.account, resolver=None).passed
    ctx = setup.render_ctx()
    block = backend.init_config(ctx)
    assert block["backend"] == "local" and state_key(ctx.tenant_id, ctx.project_id, ctx.environment_id) in block["path"]
    poc = make_setup(poc=True)
    poc_record = poc.backend(S.platform_managed)
    PlatformManagedBackend(poc_record, FakePlatformStore(), ModePolicy(poc_lookup=lambda t: t == poc.ctx.tenant_id))


def test_build_backend_picks_the_strategy_and_needs_its_client() -> None:
    setup = make_setup()
    deps = BackendDeps(default_registry(), ModePolicy(), storage=FakeStorageClient())
    record = setup.backend(S.tenant_account, AWS_CONFIG)
    assert isinstance(build_backend(record, setup.account, deps), TenantAccountBackend)
    other = make_setup()
    tfc_record = other.backend(S.tfc_workspace, {"organization": "acme", "workspace": "w"})
    with pytest.raises(StateBackendError):
        build_backend(tfc_record, other.account, deps)


@pytest.mark.parametrize("strategy, config", [
    (S.tenant_account, {"bucket": "b", "lock_table": "t", "region": "eu-west-1"}),
    (S.tfc_workspace, {"organization": "acme", "workspace": "w", "hostname": "tfe.example.com"}),
    (S.platform_managed, {}),
])
def test_valid_configs_are_accepted(strategy, config) -> None:
    assert validate_backend_config(strategy, config) == config


@pytest.mark.parametrize("strategy, config", [
    (S.tenant_account, {"bucket": "b", "secret_access_key": "x"}),
    (S.tenant_account, {"bucket": "b", "api_token": "x"}),
    (S.tfc_workspace, {"organization": "a", "workspace": "w", "token": "x"}),
    (S.tenant_account, {"bucket": "b", "password": "x"}),
    (S.tenant_account, {"bucket": "b", "extra": "x"}),
    (S.tenant_account, {}),
    (S.tenant_account, {"bucket": ""}),
    (S.tenant_account, {"bucket": 5}),
    (S.tenant_account, {"bucket": "b", "region": "AKIAABCDEFGHIJKLMNOP"}),
    (S.platform_managed, {"bucket": "b"}),
])
def test_invalid_configs_are_rejected(strategy, config) -> None:
    with pytest.raises(InvalidBackendConfigError):
        validate_backend_config(strategy, config)


@pytest.mark.parametrize("provider_id", ["aws", "gcp", "azure"])
def test_bootstrap_reference_exists_and_names_declared_outputs(provider_id) -> None:
    ref = bootstrap_reference(provider_id)
    module = REPO_ROOT / ref.module_path
    assert module.is_dir() and ref.provider_id == provider_id and ref.description
    declared = (module / "outputs.tf").read_text()
    for name in ref.outputs:
        assert f'output "{name}"' in declared


def test_bootstrap_reference_unknown_provider() -> None:
    with pytest.raises(KeyError):
        bootstrap_reference("vmware")
