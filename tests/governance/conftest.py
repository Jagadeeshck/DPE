from __future__ import annotations
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import pytest
from dpe_api.dependencies import get_runner
from dpe_api.governance.deps import GovernanceServices, get_governance_services

# Reuse the World fixture class of tests/api/conftest.py without importing a second module called "conftest".
_spec = importlib.util.spec_from_file_location("api_world", Path(__file__).parent.parent / "api" / "conftest.py")
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
World = _module.World


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        self.calls.append({"plan_only": plan_only})
        return {"outputs": {"endpoint": "db.internal"}}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DPE_WORK_ROOT", str(tmp_path))


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def clock(world) -> Clock:
    clock = Clock()
    services = GovernanceServices(clock=clock, ticket_cache_seconds=0.0)
    world.client.app.dependency_overrides[get_governance_services] = lambda: services
    world.services = services
    return clock


@pytest.fixture
def runner(world) -> FakeRunner:
    fake = FakeRunner()
    world.client.app.dependency_overrides[get_runner] = lambda: fake
    return fake
