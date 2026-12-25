"""Night_Shift in the scheduled tick: settings, business hours, time zone, isolation between tenants."""
from __future__ import annotations
import logging
from datetime import datetime, timedelta, timezone
import pytest
from dpe.secrets import SecretResolver
from dpe_store import InMemoryRepository
from dpe_worker import InMemoryJobQueue, ScheduledTasks
from dpe_worker.nightshift import NightShiftTasks, build_nightshift, parse_config
from dpe_worker.scheduled_main import build_scheduled_tasks, nightshift_enabled, nightshift_interval
from nightshift_world import NIGHT, Clock, NightWorld, make_tasks

NOON_UTC = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)  # Tuesday


def _triaged(result, world):
    return result.tenants[world.tenant_id].nightshift_triaged


def _config(**changes):
    return {"night_shift": {"enabled": True, **changes}}


def test_night_shift_is_off_without_the_flag_and_without_tenant_settings():
    repo = InMemoryRepository()
    tasks = build_scheduled_tasks(repo, SecretResolver({}), environ={})
    assert isinstance(tasks, ScheduledTasks) and tasks.nightshift is None
    assert parse_config({}) is None and parse_config({"night_shift": {"enabled": False}}) is None


def test_the_flag_builds_night_shift_and_needs_a_queue():
    repo = InMemoryRepository()
    queue = InMemoryJobQueue(repo)
    tasks = build_scheduled_tasks(repo, SecretResolver({}), queue=queue,
                                  environ={"DPE_NIGHTSHIFT_ENABLED": "true", "DPE_NIGHTSHIFT_TICK_SECONDS": "20"})
    assert isinstance(tasks.nightshift, NightShiftTasks) and tasks.nightshift_interval == timedelta(seconds=20)
    with pytest.raises(ValueError, match="DPE_NIGHTSHIFT_ENABLED"):
        build_scheduled_tasks(repo, SecretResolver({}), environ={"DPE_NIGHTSHIFT_ENABLED": "true"})


def test_the_flag_wired_worker_escalates_without_an_observability_backend(repo):
    clock = Clock()
    queue = InMemoryJobQueue(repo, clock.now) if isinstance(repo, InMemoryRepository) else None
    if queue is None:
        from dpe_worker import PostgresJobQueue
        queue = PostgresJobQueue(repo, clock.now)
    world = NightWorld(repo)
    world.grant()
    tasks = build_scheduled_tasks(repo, SecretResolver({}), clock=clock.now, queue=queue,
                                  environ={"DPE_NIGHTSHIFT_ENABLED": "true"})
    assert tasks.tick().tenants[world.tenant_id].nightshift_triaged == 1
    assert world.t.runs.list() == []  # no evidence, so no cause and no runbook: escalated
    assert "nightshift.escalated" in world.actions(world.incidents[0].id)


@pytest.mark.parametrize("value", ["", "yes please", "2"])
def test_flag_and_interval_parsers_name_only_the_variable(value):
    if value:
        with pytest.raises(ValueError) as flag:
            nightshift_enabled({"DPE_NIGHTSHIFT_ENABLED": value})
        assert "DPE_NIGHTSHIFT_ENABLED" in str(flag.value) and value not in str(flag.value)
    with pytest.raises(ValueError) as interval:
        nightshift_interval({"DPE_NIGHTSHIFT_TICK_SECONDS": "abc" + value})
    assert str(interval.value) == "DPE_NIGHTSHIFT_TICK_SECONDS must be an integer"


def test_flag_and_interval_defaults_and_minimum():
    assert nightshift_enabled({}) is False and nightshift_enabled({"DPE_NIGHTSHIFT_ENABLED": "TRUE"}) is True
    assert nightshift_interval({}) == timedelta(seconds=60)
    assert nightshift_interval({"DPE_NIGHTSHIFT_TICK_SECONDS": "1"}) == timedelta(seconds=10)


def test_only_enabled_tenants_run_and_business_hours_and_time_zone_are_honored():
    repo = InMemoryRepository()
    queue = InMemoryJobQueue(repo)
    berlin = NightWorld(repo, settings=_config(timezone="Europe/Berlin", business_days=[0, 1, 2, 3, 4]))
    utc = NightWorld(repo, settings=_config(timezone="UTC", business_days=[0, 1, 2, 3, 4]))
    off = NightWorld(repo, settings={})
    clock = Clock(NOON_UTC)  # 12:00 UTC is business hours in UTC, and 13:00 in Berlin
    tasks = make_tasks(repo, queue, clock, berlin)
    result = tasks.tick()
    assert _triaged(result, berlin) == 0 and _triaged(result, utc) == 0
    clock.value = datetime(2030, 1, 1, 17, 30, tzinfo=timezone.utc)  # 18:30 Berlin, 17:30 UTC: both out of hours
    tasks._next_nightshift = None
    result = tasks.tick()
    assert _triaged(result, berlin) == 1 and _triaged(result, utc) == 1
    assert result.tenants[off.tenant_id].nightshift_triaged == 0 and off.t.triage.list() == []
    clock.value = datetime(2030, 1, 1, 16, 30, tzinfo=timezone.utc)  # 17:30 Berlin (out), 16:30 UTC (in)
    tasks._next_nightshift = None
    second = berlin.t.incidents.create("high", "later", None)
    third = utc.t.incidents.create("high", "later", None)
    result = tasks.tick()
    assert _triaged(result, berlin) == 1 and _triaged(result, utc) == 0
    assert berlin.t.triage.get(second.id) is not None and utc.t.triage.get(third.id) is None


def test_the_tick_interval_is_honored():
    repo = InMemoryRepository()
    queue = InMemoryJobQueue(repo)
    world = NightWorld(repo)
    clock = Clock()
    tasks = make_tasks(repo, queue, clock, world, interval=timedelta(seconds=1))
    tasks.nightshift_interval = timedelta(seconds=60)
    assert tasks.maybe_tick().tenants[world.tenant_id].nightshift_triaged == 1
    world.t.incidents.create("high", "next", None)
    clock.value = NIGHT + timedelta(seconds=30)
    assert tasks.maybe_tick().tenants[world.tenant_id].nightshift_triaged == 0  # not due yet
    clock.value = NIGHT + timedelta(seconds=61)
    assert tasks.maybe_tick().tenants[world.tenant_id].nightshift_triaged == 1


class _Selective:
    """Night_Shift stand-in that raises for one tenant, with secret-shaped text in the message."""

    def __init__(self, failing: str) -> None:
        self.failing, self.seen = failing, []

    def tick(self, tenant, ctx, now):
        self.seen.append(tenant.id)
        if tenant.id == self.failing:
            raise RuntimeError("password=hunter2 api_key=abc123SECRET")
        return 1


def test_a_failing_tenant_is_counted_logged_by_type_and_does_not_stop_the_others(caplog):
    repo = InMemoryRepository()
    first, second = repo.platform.tenants.create("a"), repo.platform.tenants.create("b")
    fake = _Selective(first.id)
    tasks = ScheduledTasks(repo, None, nightshift=fake, clock=Clock().now)
    with caplog.at_level(logging.WARNING):
        result = tasks.tick()
    assert result.tenants[first.id].nightshift_errors == 1 and result.tenants[first.id].error == "RuntimeError"
    assert result.tenants[second.id].nightshift_triaged == 1 and result.tenants[second.id].error is None
    assert "RuntimeError" in caplog.text and "hunter2" not in caplog.text and "abc123SECRET" not in caplog.text
    assert set(fake.seen) == {first.id, second.id}


def test_invalid_tenant_settings_are_an_error_for_that_tenant_only():
    repo = InMemoryRepository()
    bad = repo.platform.tenants.create("bad", {"night_shift": {"enabled": True, "business_start": "not-a-time"}})
    ok = repo.platform.tenants.create("ok", {"night_shift": {"enabled": False}})
    nightshift = build_nightshift(repo, InMemoryJobQueue(repo), None, {})
    result = ScheduledTasks(repo, None, nightshift=nightshift, clock=Clock().now).tick()
    assert result.tenants[bad.id].nightshift_errors == 1 and result.tenants[bad.id].error == "ValidationError"
    assert result.tenants[ok.id].nightshift_errors == 0 and result.tenants[ok.id].error is None
