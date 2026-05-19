from __future__ import annotations

from dpe import runner as dpe_runner
from dpe_api.store import InMemoryStore

store = InMemoryStore()


def get_store() -> InMemoryStore:
    return store


def get_runner():
    return dpe_runner.deploy
