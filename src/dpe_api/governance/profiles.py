"""Governance profile resolution. Production never requires fewer than one approval (contract invariant 4)."""
from __future__ import annotations
from datetime import datetime
from typing import Any, Iterable
from dpe_api.governance.drift import validate_cron
from dpe_api.governance.models import RECURRENCES, ChangeWindow, GovernanceProfile
from dpe_api.governance.windows import aware
PRODUCTION_MIN_APPROVALS = 1
def is_production(env_type: Any) -> bool:
    return getattr(env_type, "value", env_type) == "production"
def default_profile(env_type: Any) -> GovernanceProfile:
    return GovernanceProfile(required_approvals=PRODUCTION_MIN_APPROVALS if is_production(env_type) else 0)
def resolve_profile(env_type: Any, env_profile: GovernanceProfile | None,
                    tenant_default: GovernanceProfile | None) -> GovernanceProfile:
    """Environment profile, else tenant default, else built-in. Production is floored at one approval."""
    chosen = env_profile or tenant_default or default_profile(env_type)
    if is_production(env_type) and chosen.required_approvals < PRODUCTION_MIN_APPROVALS:
        chosen = chosen.model_copy(update={"required_approvals": PRODUCTION_MIN_APPROVALS})
    return chosen
def with_freezes(profile: GovernanceProfile, freezes: Iterable[Any], environment_id: str,
                 now: datetime) -> GovernanceProfile:
    """Fold stored freezes into the profile. A freeze without environment ids covers every environment."""
    now = aware(now)
    for freeze in freezes:
        covers = not freeze.environment_ids or environment_id in freeze.environment_ids
        if covers and aware(freeze.start) <= now <= aware(freeze.end):
            return profile.model_copy(update={"freeze_active": True})
    return profile
def validate_profile(profile: GovernanceProfile, env_type: Any = None) -> None:
    """Raise ValueError (422) for a profile that is not allowed. ``env_type=None`` is the tenant default."""
    if is_production(env_type) and profile.required_approvals < PRODUCTION_MIN_APPROVALS:
        raise ValueError("a production environment requires at least 1 approval")
    if profile.drift_schedule is not None:
        validate_cron(profile.drift_schedule)
    for window in profile.allowed_windows:
        _validate_window(window)
def _validate_window(window: ChangeWindow) -> None:
    if window.recurrence is not None and window.recurrence not in RECURRENCES:
        raise ValueError(f"unsupported window recurrence {window.recurrence!r}; use daily, weekly or null")
    if aware(window.end) < aware(window.start):
        raise ValueError("a change window must end after it starts")
