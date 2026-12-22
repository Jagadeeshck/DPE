from __future__ import annotations

import pytest

from access_world import World


@pytest.fixture
def world() -> World:
    return World()
