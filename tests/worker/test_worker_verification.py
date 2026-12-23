from __future__ import annotations

import dataclasses
import logging
from datetime import timedelta

from aws_world import ACCOUNT, OTHER_ACCOUNT, SENTINEL, make_assume_role_world
from worker_world import FakeClock, JsonBackend, make_world

from dpe.secrets import SecretResolver
from dpe_providers import default_registry
from dpe_providers.aws import AwsAdapter
from dpe_providers.registry import ProviderRegistry
from dpe_state import ModePolicy
from dpe_store.models import ConnectionStatus, StateBackendStatus
from dpe_worker.verification import CompositeTick, VerificationTasks


def _resolver(backend=None) -> SecretResolver:
    return SecretResolver({"aws-secretsmanager": backend or JsonBackend("external-id-for-tests-5678")})


def _tasks(world, registry=None, resolver=None, clock=None, **kwargs) -> VerificationTasks:
    clock = clock or FakeClock()
    return VerificationTasks(world.repo, registry or default_registry(), resolver or _resolver(), None,
                             world.backend_factory(), ModePolicy(), clock=clock.now, **kwargs)


def _registry(probe) -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register(AwsAdapter(probe=probe))
    return registry


def _pending_assume_role_world():
    world = make_assume_role_world()
    t = world.t
    connection = t.connections.get(t.accounts.get(world.account.id).connection_id)
    t.accounts.set_status(world.account.id, ConnectionStatus.pending)
    t.state_backends.set_status(world.backend.id, StateBackendStatus.pending)
    return world, connection


def _statuses(world, connection_id):
    t = world.t
    return (t.connections.get(connection_id).status, t.accounts.get(world.account.id).status,
            t.state_backends.get(world.backend.id).status)


def test_one_tick_activates_connection_account_and_backend() -> None:
    world = make_world(backend="pending", account_active=False)
    connection_id = world.t.accounts.get(world.account.id).connection_id
    assert _statuses(world, connection_id) == (ConnectionStatus.pending, ConnectionStatus.pending,
                                               StateBackendStatus.pending)
    result = _tasks(world).tick()
    assert _statuses(world, connection_id) == (ConnectionStatus.active, ConnectionStatus.active,
                                               StateBackendStatus.active)
    outcome = result.tenants[world.ctx.tenant_id]
    assert (outcome.connections, outcome.accounts, outcome.backends, outcome.error) == (1, 1, 1, None)


def test_assume_role_account_is_active_when_probe_returns_the_registered_account() -> None:
    world, connection = _pending_assume_role_world()
    t = world.t
    t.connections.set_status(connection.id, ConnectionStatus.pending)
    seen = []

    def probe(conn, external_id):
        seen.append((conn.role, conn.account_id, external_id))
        return ACCOUNT

    _tasks(world, _registry(probe)).tick()
    assert _statuses(world, connection.id) == (ConnectionStatus.active, ConnectionStatus.active,
                                               StateBackendStatus.active)
    assert seen == [(connection.metadata["role_arn"], ACCOUNT, "external-id-for-tests-5678")]


def test_wrong_account_fails_the_account_and_then_the_backend() -> None:
    world, connection = _pending_assume_role_world()
    _tasks(world, _registry(lambda conn, external_id: OTHER_ACCOUNT)).tick()
    assert _statuses(world, connection.id) == (ConnectionStatus.active, ConnectionStatus.failed,
                                               StateBackendStatus.failed)


def test_role_arn_in_another_account_fails_without_any_sts_call() -> None:
    world = make_assume_role_world({"role_arn": f"arn:aws:iam::{OTHER_ACCOUNT}:role/dpe-deployer"})
    t = world.t
    t.accounts.set_status(world.account.id, ConnectionStatus.pending)
    probed = []

    def probe(conn, external_id):
        probed.append(conn)
        return ACCOUNT

    _tasks(world, _registry(probe)).tick()
    assert t.accounts.get(world.account.id).status == ConnectionStatus.failed
    assert probed == []  # the probe is the only place that calls STS


def test_probe_error_fails_the_account_without_logging_its_text(caplog) -> None:
    world, connection = _pending_assume_role_world()

    def probe(conn, external_id):
        raise RuntimeError(SENTINEL)

    with caplog.at_level(logging.DEBUG):
        _tasks(world, _registry(probe)).tick()
    assert t_status(world) == ConnectionStatus.failed
    assert SENTINEL not in caplog.text


def t_status(world):
    return world.t.accounts.get(world.account.id).status


def test_adapter_without_probe_support_falls_back_to_scope_check() -> None:
    world, connection = _pending_assume_role_world()

    class NoProbe(AwsAdapter):
        def check_connection(self, conn, resolver):
            raise NotImplementedError

    registry = ProviderRegistry()
    registry.register(NoProbe())
    _tasks(world, registry).tick()
    assert t_status(world) == ConnectionStatus.active


def test_other_providers_keep_the_scope_only_check() -> None:
    world = make_world(backend="pending", account_active=False)

    class Boom(AwsAdapter):
        provider_id = "aws"

        def check_connection(self, conn, resolver):
            raise AssertionError("not called without auth_mode aws_assume_role")

    registry = ProviderRegistry()
    registry.register(Boom())
    _tasks(world, registry).tick()
    assert t_status(world) == ConnectionStatus.active


def test_backend_waits_while_its_account_is_pending() -> None:
    world = make_world(backend="pending", account_active=False)
    tasks = _tasks(world)
    assert tasks._backend(world.t, world.backend) is False
    assert world.t.state_backends.get(world.backend.id).status == StateBackendStatus.pending


def test_failed_connection_fails_account_and_backend() -> None:
    world = make_world(backend="pending", account_active=False)
    tasks = _tasks(world, resolver=SecretResolver({}))  # no backend registered for the reference
    tasks.tick()
    connection_id = world.t.accounts.get(world.account.id).connection_id
    assert _statuses(world, connection_id) == (ConnectionStatus.failed, ConnectionStatus.failed,
                                               StateBackendStatus.failed)


def test_suspended_tenant_is_skipped() -> None:
    world = make_world(backend="pending", account_active=False, suspended=True)
    result = _tasks(world).tick()
    assert world.ctx.tenant_id not in result.tenants
    connection_id = world.t.accounts.get(world.account.id).connection_id
    assert world.repo.for_tenant(dataclasses.replace(world.ctx)).connections.get(connection_id).status \
        == ConnectionStatus.pending


def test_resolver_failure_with_sentinel_text_leaves_no_trace(caplog) -> None:
    world, connection = _pending_assume_role_world()
    world.t.connections.set_status(connection.id, ConnectionStatus.pending)

    class Failing:
        def fetch(self, name: str) -> str:
            raise RuntimeError(f"denied {SENTINEL}")

    with caplog.at_level(logging.DEBUG):
        _tasks(world, resolver=_resolver(Failing())).tick()
    assert _statuses(world, connection.id) == (ConnectionStatus.failed, ConnectionStatus.failed,
                                               StateBackendStatus.failed)
    assert SENTINEL not in caplog.text
    events = world.t.audit.list()
    assert events and all(SENTINEL not in repr(e) for e in events)


def test_assume_role_connection_without_role_arn_fails() -> None:
    world = make_assume_role_world({"role_arn": ""})
    connection = world.t.connections.list()[-1]
    assert connection.status == ConnectionStatus.pending
    _tasks(world).tick()
    assert world.t.connections.get(connection.id).status == ConnectionStatus.failed


def test_maybe_tick_waits_for_the_interval() -> None:
    world = make_world(backend=None)
    clock = FakeClock()
    tasks = _tasks(world, clock=clock, interval=timedelta(seconds=10))
    assert tasks.maybe_tick() is not None
    assert tasks.maybe_tick() is None
    clock.advance(10)
    assert tasks.maybe_tick() is not None


def test_composite_tick_isolates_a_failing_child() -> None:
    calls = []

    class Bad:
        def maybe_tick(self):
            raise RuntimeError(SENTINEL)

    class Good:
        def maybe_tick(self):
            calls.append("good")

    CompositeTick(Bad(), Good()).maybe_tick()
    assert calls == ["good"]
