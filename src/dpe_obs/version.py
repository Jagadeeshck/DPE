"""Elasticsearch and Kibana version gate: DataObs requires 9.6 or later (requirements 20.16, 20.17)."""
from __future__ import annotations

import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

MIN_VERSION = (9, 6)
SRE_FEATURES = ("alerting", "ml", "slo", "cases")

_VERSION_RE = re.compile(r"^\s*v?([0-9]+)\.([0-9]+)(?:\.([0-9]+))?")


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    match = _VERSION_RE.match(text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def is_supported(text: str | None) -> bool:
    parsed = parse_version(text)
    return parsed is not None and parsed[:2] >= MIN_VERSION


class VersionStatus(BaseModel):
    status: Literal["ok", "degraded", "unsupported_version"]
    elasticsearch_version: str | None = None
    kibana_version: str | None = None
    disabled_features: list[str] = Field(default_factory=list)

    def feature_enabled(self, feature: str) -> bool:
        return self.status == "ok" and feature not in self.disabled_features


def evaluate_versions(elasticsearch_version: str | None, kibana_version: str | None) -> VersionStatus:
    """Both versions must be 9.6 or later. An unparseable version counts as unsupported."""
    if is_supported(elasticsearch_version) and is_supported(kibana_version):
        return VersionStatus(
            status="ok", elasticsearch_version=elasticsearch_version, kibana_version=kibana_version
        )
    return VersionStatus(
        status="unsupported_version",
        elasticsearch_version=elasticsearch_version,
        kibana_version=kibana_version,
        disabled_features=list(SRE_FEATURES),
    )


def detect_versions(es_info: Callable[[], dict[str, Any]],
                    kibana_status: Callable[[], dict[str, Any]]) -> VersionStatus:
    """Read versions from ``GET /`` (Elasticsearch) and ``GET /api/status`` (Kibana). Failures give ``degraded``."""
    try:
        es_version = str(es_info()["version"]["number"])
        kibana_version = str(kibana_status()["version"]["number"])
    except Exception:  # noqa: BLE001 - detection must never raise into the deployment flow
        return VersionStatus(status="degraded", disabled_features=list(SRE_FEATURES))
    return evaluate_versions(es_version, kibana_version)
