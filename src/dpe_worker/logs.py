"""Structured run logs. Every message and field passes the Redactor before it is written (invariant 8)."""
from __future__ import annotations

from typing import Any

from dpe.secrets import Redactor
from dpe_store.models import RunLogRecord
from dpe_store.protocol import TenantRepository

LEVELS = ("debug", "info", "warning", "error")


class RunLogger:
    """Writes redacted lines to ``repo.run_logs`` for one run. Allowed for suspended tenants, like the audit log."""

    def __init__(self, tenant_repo: TenantRepository, run_id: str, redactor: Redactor | None = None) -> None:
        self._repo = tenant_repo
        self._run_id = run_id
        self._redactor = redactor or Redactor()

    @property
    def redactor(self) -> Redactor:
        return self._redactor

    def log(self, level: str, message: str, **fields: Any) -> RunLogRecord | None:
        level = level if level in LEVELS else "info"
        return self._repo.run_logs.append(self._run_id, level, self._redactor.scrub_text(str(message)),
                                          self._redactor.scrub(fields) if fields else None)


def read_logs(tenant_repo: TenantRepository, run_id: str, after_seq: int = 0,
              limit: int | None = None) -> list[RunLogRecord]:
    """Return the run's log lines in write order. Another tenant's run gives an empty list."""
    return tenant_repo.run_logs.list(run_id, after_seq=after_seq, limit=limit)
