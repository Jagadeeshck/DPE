"""Pure helpers that turn a stored Blueprint diff or a day-2 operation into new component lists."""
from __future__ import annotations

import copy
from typing import Any

# The RemediationAgent reads these settings with a default of 1 when they are absent.
SETTING_DEFAULTS: dict[str, Any] = {"node_count": 1, "partitions": 1}
SCALE_SETTINGS = frozenset({"node_count", "partitions", "replicas", "instance_type", "disk_size_gb"})
_SCALARS = (str, int, float, bool)


class DiffError(ValueError):
    """The diff or operation is malformed."""


class StaleDiffError(DiffError):
    """The diff's ``from`` values no longer match the blueprint."""


def _find(components: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((c for c in components if c.get("name") == name), None)


def apply_blueprint_diff(components: list[dict[str, Any]], diff: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a copy of ``components`` with ``diff`` applied. Every ``from`` must equal the current value."""
    if set(diff) - {"update"}:
        raise DiffError("only update diffs are supported")
    result = copy.deepcopy(components)
    for name, changes in (diff.get("update") or {}).items():
        component = _find(result, name)
        if component is None:
            raise StaleDiffError(f"component {name} is not in the blueprint")
        settings = component.setdefault("settings", {}) or {}
        component["settings"] = settings
        for setting, change in changes.items():
            if not isinstance(change, dict) or set(change) != {"from", "to"} or not isinstance(change["to"], _SCALARS):
                raise DiffError(f"invalid change for {name}.{setting}")
            current = settings.get(setting, SETTING_DEFAULTS.get(setting))
            if current != change["from"]:
                raise StaleDiffError(f"{name}.{setting} changed since the proposal")
            settings[setting] = change["to"]
    return result


def build_day2_components(components: list[dict[str, Any]], operation: str, component: str | None,
                          settings: dict[str, Any] | None, version: str | None) -> list[dict[str, Any]]:
    """New component list for ``scale``, ``config_change`` and ``upgrade``."""
    if not component:
        raise DiffError("component is required")
    result = copy.deepcopy(components)
    target = _find(result, component)
    if target is None:
        raise DiffError(f"component {component} is not in the blueprint")
    current = target.get("settings") or {}
    target["settings"] = current
    if operation == "upgrade":
        if not version:
            raise DiffError("version is required for upgrade")
        current["version"] = version
        return result
    if not settings:
        raise DiffError("settings are required")
    if operation == "scale" and set(settings) - SCALE_SETTINGS:
        raise DiffError("scale accepts only: " + ", ".join(sorted(SCALE_SETTINGS)))
    current.update(settings)
    return result
