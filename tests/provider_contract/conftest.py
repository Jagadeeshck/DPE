from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from dpe_providers import default_registry
from dpe_providers.contract import RenderContext

REPO_ROOT = Path(__file__).resolve().parents[2]
TENANT = "tenant-a"
PLANTED_SECRET = "Zx9!planted-not-a-real-secret"


@dataclass
class FakeBlueprint:
    components: list[dict[str, Any]] = field(default_factory=list)


def provider_ids() -> list[str]:
    return [info.provider_id for info in default_registry().list()]


@pytest.fixture(params=provider_ids())
def adapter(request: pytest.FixtureRequest):
    return default_registry().get(request.param)


@pytest.fixture
def ctx() -> RenderContext:
    return RenderContext(
        tenant_id=TENANT,
        project_id="proj1",
        environment_id="dev",
        region="us-east-1",
        state_bucket="state-bucket",
        state_lock_table="state-lock",
    )


def full_blueprint(adapter) -> FakeBlueprint:
    comps = []
    for cap in adapter.capabilities():
        comps.append({"type": cap.component.value, "mode": sorted(cap.modes)[0]})
    return FakeBlueprint(comps)
