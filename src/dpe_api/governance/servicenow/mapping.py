"""Tenant field and state mappings for the ServiceNow change_request table."""

from __future__ import annotations
from typing import Any, Mapping
from dpe_api.governance.servicenow.models import CANONICAL_STATES
from dpe_store.models import ChangeRequestKind

SERVICENOW = "servicenow"
DEFAULT_FIELD_MAPPING: dict[str, str] = {
    "state": "state",
    "planned_start": "start_date",
    "planned_end": "end_date",
    "change_request_id": "u_dpe_change_request_id",
    "short_description": "short_description",
    "description": "description",
    "type": "type",
    "close_code": "close_code",
    "close_notes": "close_notes",
    "work_notes": "work_notes",
}
# ServiceNow change_request.state values, plus the canonical names themselves.
DEFAULT_STATE_MAPPING: dict[str, str] = {
    "-5": "new",
    "-4": "assess",
    "-3": "authorize",
    "-2": "scheduled",
    "-1": "implement",
    "0": "review",
    "3": "closed",
    "4": "cancelled",
    **{name: name for name in sorted(CANONICAL_STATES)},
}
# These never map to anything else, so a tenant mapping cannot turn a closed or cancelled ticket into an open one.
TERMINAL_KEYS = {"3": "closed", "4": "cancelled", "closed": "closed", "cancelled": "cancelled"}
CHANGE_TYPES = ("normal", "standard", "emergency")


class MappingError(ValueError):
    pass


class ServiceNowMapping:
    def __init__(
        self,
        field_mapping: Mapping[str, str] | None = None,
        state_mapping: Mapping[str, str] | None = None,
        default_change_type: str = "normal",
    ) -> None:
        fields = {**DEFAULT_FIELD_MAPPING, **(field_mapping or {})}
        unknown = set(fields) - set(DEFAULT_FIELD_MAPPING)
        if unknown:
            raise MappingError(f"unknown field_mapping keys: {sorted(unknown)}")
        if any(
            not isinstance(v, str) or not v or len(v) > 64 or not v.replace("_", "").replace(".", "").isalnum()
            for v in fields.values()
        ):
            raise MappingError("field_mapping values must be ServiceNow column names")
        states = {**DEFAULT_STATE_MAPPING, **{str(k): v for k, v in (state_mapping or {}).items()}}
        if any(v not in CANONICAL_STATES for v in states.values()):
            raise MappingError("state_mapping values must be canonical states")
        if default_change_type not in CHANGE_TYPES:
            raise MappingError("default_change_type must be normal, standard or emergency")
        states.update(TERMINAL_KEYS)
        self.field_mapping = fields
        self.state_mapping = states
        self.default_change_type = default_change_type

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> ServiceNowMapping:
        return cls(
            config.get("field_mapping"), config.get("state_mapping"), config.get("default_change_type", "normal")
        )

    def map_state(self, value: Any) -> str | None:
        """The canonical state for a raw ServiceNow value or a canonical name, or None when unknown."""
        return self.state_mapping.get(str(value))

    def change_type(self, kind: ChangeRequestKind | str) -> str:
        """Break-glass maps to an emergency change, everything else to the tenant default (normal or standard)."""
        return (
            "emergency"
            if str(getattr(kind, "value", kind)) == ChangeRequestKind.break_glass.value
            else self.default_change_type
        )

    def to_config(self) -> dict[str, Any]:
        return {
            "field_mapping": dict(self.field_mapping),
            "state_mapping": dict(self.state_mapping),
            "default_change_type": self.default_change_type,
        }
