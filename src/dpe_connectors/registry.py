"""ConnectorRegistry keyed by platform id."""

from __future__ import annotations

import re

from dpe_connectors.contract import Connector
from dpe_connectors.models import CONTRACT_VERSION, ConnectorInfo

_PLATFORM_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}\Z")


def _major(version: str) -> str:
    return version.split(".", 1)[0]


class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, Connector] = {}

    def register(self, c: Connector) -> None:
        if not isinstance(c, Connector):
            raise TypeError("object does not implement the Connector protocol")
        if not _PLATFORM_RE.match(c.platform_id):
            raise ValueError(f"invalid platform_id: {c.platform_id!r}")
        if _major(c.contract_version) != _major(CONTRACT_VERSION):
            raise ValueError(f"connector {c.platform_id} has contract {c.contract_version}, need {CONTRACT_VERSION}")
        if c.platform_id in self._connectors:
            raise ValueError(f"connector already registered: {c.platform_id}")
        self._connectors[c.platform_id] = c

    def get(self, platform_id: str) -> Connector:
        try:
            return self._connectors[platform_id]
        except KeyError:
            raise KeyError(f"unknown connector: {platform_id}") from None

    def list(self) -> list[ConnectorInfo]:
        return [
            ConnectorInfo(platform_id=pid, contract_version=c.contract_version, capabilities=c.capabilities())
            for pid, c in sorted(self._connectors.items())
        ]
