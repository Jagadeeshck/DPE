"""The pure ticket gate. No I/O: the caller fetches the ticket and passes it in."""
from __future__ import annotations
from datetime import datetime, timezone
from dpe_api.governance.servicenow.mapping import ServiceNowMapping
from dpe_api.governance.servicenow.models import TicketCheck, TicketState

ACCEPTED_STATES = frozenset({"approved", "scheduled"})
REFUSED_STATES = frozenset({"cancelled", "closed"})
def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def check_ticket(state: TicketState | None, change_request_id: str | None, now: datetime,
                 mapping: ServiceNowMapping | None = None, reachable: bool = True) -> TicketCheck:
    """``valid`` only for an approved or scheduled ticket, inside its planned window, that names this change request.

    An unreachable ticket system gives ``unverified``. Cancelled and closed tickets never pass, whatever the mapping.
    """
    if not reachable:
        return TicketCheck(status="unverified")
    if state is None:
        return TicketCheck(status="invalid")
    mapping = mapping or ServiceNowMapping()
    mapped = mapping.map_state(state.state)
    observed = TicketCheck(status="invalid", observed_state=state.state, planned_start=state.planned_start,
                           planned_end=state.planned_end)
    if state.state in REFUSED_STATES or mapped in REFUSED_STATES or mapped not in ACCEPTED_STATES:
        return observed
    if state.planned_start is None or state.planned_end is None:
        return observed
    if not _aware(state.planned_start) <= _aware(now) <= _aware(state.planned_end):
        return observed
    if change_request_id is None or state.change_request_id != change_request_id:
        return observed
    return observed.model_copy(update={"status": "valid"})
