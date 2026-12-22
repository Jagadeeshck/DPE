from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from dpe_providers import default_registry
from dpe_state import (
    ModePolicy, StateBackendError, StrategyNotAllowedError, TenantAccountBackend, activate_backend, build_backend,
    BackendDeps, status_from_check, tenant_is_poc,
)
from dpe_state.models import BackendCheck, CheckResult
from dpe_store.models import StateBackendStatus, StateBackendStrategy as S
from state_fakes import FakePlatformStore, FakeStorageClient, FakeTfcClient, make_setup

CONFIGS = {
    S.tenant_account: {"bucket": "tf-state-example", "lock_table": "tf-lock-example"},
    S.tfc_workspace: {"organization": "acme", "workspace": "ws-orders"},
    S.platform_managed: None,
}


def _deps(access: bool, lock: bool, encryption: bool, policy: ModePolicy) -> BackendDeps:
    return BackendDeps(
        default_registry(), policy,
        storage=FakeStorageClient(access=access, lock=lock, encryption=encryption),
        tfc=FakeTfcClient(access=access, lock=lock, encryption=encryption),
        platform=FakePlatformStore(access=access, lock=lock, encryption=encryption),
    )


# Feature: dpe-multitenant-platform, Property 31: State backend activation and mode restriction
@settings(max_examples=100, deadline=None)
@given(access=st.booleans(), lock=st.booleans(), encryption=st.booleans(), strategy=st.sampled_from(list(S)),
       dev_mode=st.booleans(), poc=st.booleans())
def test_property_31_activation_and_mode_restriction(access, lock, encryption, strategy, dev_mode, poc) -> None:
    setup = make_setup(poc=poc)
    record = setup.backend(strategy, CONFIGS[strategy])
    policy = ModePolicy(dev_mode=dev_mode, poc_lookup=lambda tenant_id: tenant_is_poc(
        setup.repo.platform.tenants.get(tenant_id)))
    allowed = strategy != S.platform_managed or dev_mode or poc
    assert policy.allows(strategy, setup.ctx.tenant_id) is allowed
    deps = _deps(access, lock, encryption, policy)
    if not allowed:
        with pytest.raises(StrategyNotAllowedError):
            build_backend(record, setup.account, deps)
        return
    backend = build_backend(record, setup.account, deps)
    check = backend.verify(setup.account, resolver=None)
    assert (check.access.ok, check.lock.ok, check.encryption.ok) == (access, lock, encryption)
    updated = activate_backend(setup.t, record, backend, setup.account, resolver=None, policy=policy)
    expected = StateBackendStatus.active if access and lock and encryption else StateBackendStatus.failed
    assert updated.status == expected and updated.verified_at is not None
    assert setup.t.state_backends.get(record.id).status == expected


def test_status_from_check_needs_all_three() -> None:
    ok, bad = CheckResult(True), CheckResult(False, "no")
    assert status_from_check(BackendCheck(ok, ok, ok)) == StateBackendStatus.active
    for check in (BackendCheck(bad, ok, ok), BackendCheck(ok, bad, ok), BackendCheck(ok, ok, bad)):
        assert status_from_check(check) == StateBackendStatus.failed


def test_platform_managed_is_refused_before_any_verify_call() -> None:
    setup = make_setup()
    record = setup.backend(S.platform_managed)
    store = FakePlatformStore()
    allowed = ModePolicy(dev_mode=True)
    backend = build_backend(record, setup.account, BackendDeps(default_registry(), allowed, platform=store))
    with pytest.raises(StrategyNotAllowedError):
        activate_backend(setup.t, record, backend, setup.account, None, ModePolicy())
    assert store.calls == []
    assert setup.t.state_backends.get(record.id).status == StateBackendStatus.pending


def test_activation_of_a_missing_record_fails() -> None:
    setup, other = make_setup(), make_setup()
    record = setup.backend(S.tenant_account, CONFIGS[S.tenant_account])
    backend = TenantAccountBackend(record, setup.account, FakeStorageClient(), default_registry())
    with pytest.raises(StateBackendError):
        activate_backend(other.t, record, backend, setup.account, None, ModePolicy())
