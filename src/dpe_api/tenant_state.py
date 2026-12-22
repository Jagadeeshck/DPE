"""Per-tenant API state that has no repository table yet.

Handoff to WS2: run logs, tenant policy overrides and stored per-run policy evaluations move into repository
tables (with tenant_id and row-level security). Until then they live here, and every access takes a ``tenant_id``.
"""
from __future__ import annotations
import threading
from datetime import datetime, timezone
from typing import Any


class TenantState:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._logs: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self._policies: dict[str, dict[str, dict[str, Any]]] = {}
        self._evaluations: dict[str, dict[str, list[dict[str, Any]]]] = {}

    def append_log(self, tenant_id: str, run_id: str, message: str, level: str = "info") -> None:
        with self._lock:
            lines = self._logs.setdefault(tenant_id, {}).setdefault(run_id, [])
            lines.append({"seq": len(lines) + 1, "ts": datetime.now(timezone.utc).isoformat(), "level": level,
                          "message": message})

    def logs(self, tenant_id: str, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(line) for line in self._logs.get(tenant_id, {}).get(run_id, []) if line["seq"] > after_seq]

    def get_policies(self, tenant_id: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._policies.get(tenant_id, {}).items()}

    def set_policies(self, tenant_id: str, overrides: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            self._policies[tenant_id] = {k: dict(v) for k, v in overrides.items()}

    def set_evaluation(self, tenant_id: str, run_id: str, results: list[dict[str, Any]]) -> None:
        with self._lock:
            self._evaluations.setdefault(tenant_id, {})[run_id] = [dict(r) for r in results]

    def has_evaluation(self, tenant_id: str, run_id: str) -> bool:
        with self._lock:
            return run_id in self._evaluations.get(tenant_id, {})

    def get_evaluation(self, tenant_id: str, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._evaluations.get(tenant_id, {}).get(run_id, [])]
