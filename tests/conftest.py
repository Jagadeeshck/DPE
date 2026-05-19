from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


@pytest.fixture(autouse=True)
def api_auth_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPE_API_TOKEN", "test-admin-token")
    monkeypatch.delenv("DPE_API_USERS", raising=False)
    monkeypatch.delenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", raising=False)


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-admin-token"}
