"""Value types of the ticket integration. ``TicketCheck`` lives in ``dpe_api.governance.models``."""
from __future__ import annotations
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict
from dpe_api.governance.models import TicketCheck

__all__ = ["CANONICAL_STATES", "ChangeOutcome", "TicketCheck", "TicketRef", "TicketState", "TicketStateName"]
TicketStateName = Literal["new", "assess", "authorize", "approved", "scheduled", "implement", "review", "closed",
                          "cancelled"]
CANONICAL_STATES = frozenset(TicketStateName.__args__)  # type: ignore[attr-defined]
class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)
class TicketRef(_Frozen):
    number: str
class TicketState(_Frozen):
    """The ticket as the gate sees it. ``state`` is already mapped to the canonical vocabulary by the client."""
    state: TicketStateName
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    change_request_id: str | None = None
class ChangeOutcome(_Frozen):
    status: Literal["applied", "failed", "cancelled"]
    summary: str
    evidence_link: str | None = None
