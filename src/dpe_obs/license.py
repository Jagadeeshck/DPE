"""Elasticsearch license detection and the license gate for alerting, SLO and anomaly detection.

``GET /_license`` reports the type (``trial``, ``basic``, ``gold``, ``platinum``, ``enterprise``), the status and the
expiry. The bundled pilot stack runs on an Elastic trial license; ``basic`` has no expiry and lacks the features
below. ``parse_license`` never raises: anything it cannot read becomes ``unknown``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel

from dpe_obs.version import VersionStatus

LicenseType = Literal["trial", "basic", "gold", "platinum", "enterprise", "unknown"]
LicenseState = Literal["active", "expired", "invalid", "unknown"]

_TYPES = ("trial", "basic", "gold", "platinum", "enterprise")
_STATES = ("active", "expired", "invalid")

# Minimum license per DPE capability. https://www.elastic.co/subscriptions lists alerting actions and the custom
# threshold rule, SLOs and machine learning anomaly detection above the free tier. The page's tier columns were not
# machine-readable when this was written, so the table is deliberately strict: trial, platinum or enterprise with
# status active. Relax an entry only after reading the tier on the page.
ALLOWED_TYPES = ("trial", "platinum", "enterprise")
FEATURE_MIN_LICENSE: dict[str, tuple[str, ...]] = {
    "alerting": ALLOWED_TYPES,
    "slo": ALLOWED_TYPES,
    "anomaly": ALLOWED_TYPES,
}
_VERSION_FEATURE = {"alerting": "alerting", "slo": "slo", "anomaly": "ml"}


class LicenseStatus(BaseModel):
    type: LicenseType = "unknown"
    status: LicenseState = "unknown"
    expires_at: str | None = None


def parse_license(es_license: Any) -> LicenseStatus:
    """Map the ``GET /_license`` response to a ``LicenseStatus``. Never raises."""
    try:
        data = es_license["license"]
        type_ = str(data.get("type", "")).lower()
        state = str(data.get("status", "")).lower()
        expires: str | None = None
        millis = data.get("expiry_date_in_millis")
        if isinstance(millis, (int, float)) and not isinstance(millis, bool) and type_ != "basic" and millis > 0:
            expires = datetime.fromtimestamp(millis / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return LicenseStatus(type=type_ if type_ in _TYPES else "unknown",
                             status=state if state in _STATES else "unknown", expires_at=expires)
    except Exception:  # noqa: BLE001 - an unreadable license is reported as unknown, never raised
        return LicenseStatus()


def license_allows(license: LicenseStatus | None, feature: str) -> bool:
    return license is not None and license.status == "active" and license.type in FEATURE_MIN_LICENSE[feature]


def capability_reasons(license: LicenseStatus | None, versions: VersionStatus) -> dict[str, str]:
    """``{feature: reason}`` for every feature that is disabled: ``version_unsupported``, ``license_basic``,
    ``license_expired`` or ``license_unknown``. An unsupported or degraded version takes precedence."""
    reasons: dict[str, str] = {}
    for feature, version_feature in _VERSION_FEATURE.items():
        version_off = versions.status == "ok" and not versions.feature_enabled(version_feature)
        if versions.status == "unsupported_version" or version_off:
            reasons[feature] = "version_unsupported"
            continue
        reason = _license_reason(license, feature) or ("license_unknown" if versions.status == "degraded" else None)
        if reason:
            reasons[feature] = reason
    return reasons


def _license_reason(license: LicenseStatus | None, feature: str) -> str | None:
    if license is None or license.type == "unknown" or license.status in ("unknown", "invalid"):
        return "license_unknown"
    if license.status == "expired":
        return "license_expired"
    if license.type not in FEATURE_MIN_LICENSE[feature]:
        return "license_basic"
    return None
