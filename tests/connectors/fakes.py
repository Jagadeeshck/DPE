"""Fakes for external systems: a Snowflake client and a secret resolver."""

from __future__ import annotations

from typing import Any

from dpe_connectors.models import SecretValue
from dpe_store.models import SecretRef


class FakeSnowflakeClient:
    def __init__(self, rows: dict[str, list[dict[str, Any]]] | None = None, fail_on: str | None = None) -> None:
        self.executed: list[str] = []
        self.closed = False
        self._rows = rows or {}
        self._fail_on = fail_on
        self.roles: set[str] = set()

    def execute(self, sql: str) -> list[dict[str, Any]]:
        self.executed.append(sql)
        if self._fail_on and self._fail_on in sql:
            raise RuntimeError("boom super-secret-value")
        if sql.startswith("CREATE ROLE IF NOT EXISTS"):
            self.roles.add(sql.split('"')[1])
        if sql.startswith("DROP ROLE IF EXISTS"):
            self.roles.discard(sql.split('"')[1])
        if sql.startswith("SHOW ROLES LIKE"):
            name = sql.split("'")[1]
            return [{"name": name}] if name in self.roles else []
        for prefix, rows in self._rows.items():
            if sql.startswith(prefix):
                return rows
        return []

    def close(self) -> None:
        self.closed = True


class FakeResolver:
    def __init__(self, value: str = "fake-private-key", fail: bool = False) -> None:
        self._value = value
        self._fail = fail

    def resolve(self, ref: SecretRef) -> SecretValue:
        if self._fail:
            raise LookupError(f"cannot resolve {ref.name} {self._value}")
        return SecretValue(self._value)


def secret_ref(tenant: str) -> SecretRef:
    return SecretRef(backend="env", name="SNOWFLAKE_ADMIN_KEY", scope=tenant)
