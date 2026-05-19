from __future__ import annotations

from dpe import runner as dpe_runner
from dpe_api.store import FileStore

store = FileStore()


def get_store() -> FileStore:
    return store


def get_runner():
    return dpe_runner.deploy
