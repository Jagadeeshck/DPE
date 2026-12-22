"""Fakes of external systems for the governance tests: a ticket system, an HTTP transport and a notifier."""

from __future__ import annotations
from datetime import datetime
from typing import Any, Callable
from dpe_api.governance.servicenow.client import TicketSystemUnavailable
from dpe_api.governance.servicenow.models import ChangeOutcome, TicketRef, TicketState


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def notify(self, event: str, payload: dict) -> None:
        self.events.append((event, payload))


class FakeServiceNow:
    """A TicketClient with settable tickets and reachability."""

    def __init__(self) -> None:
        self.reachable = True
        self.fail_updates = False
        self.lookups = 0
        self.tickets: dict[str, TicketState] = {}
        self.created: list[tuple[Any, Any]] = []
        self.updates: list[tuple[str, ChangeOutcome]] = []

    def set_ticket(
        self, number: str, state: str, start: datetime | None, end: datetime | None, change_request_id: str | None
    ) -> None:
        self.tickets[number] = TicketState(
            state=state, planned_start=start, planned_end=end, change_request_id=change_request_id
        )

    def _check(self) -> None:
        if not self.reachable:
            raise TicketSystemUnavailable("ticket system is unreachable")

    def create_change(self, pkg: Any, kind: Any = "standard") -> TicketRef:
        self._check()
        self.created.append((pkg, kind))
        return TicketRef(number=f"CHG{len(self.created):07d}")

    def get_change(self, ref: TicketRef) -> TicketState | None:
        self.lookups += 1
        self._check()
        return self.tickets.get(ref.number)

    def update_change(self, ref: TicketRef, outcome: ChangeOutcome) -> None:
        self._check()
        if self.fail_updates:
            raise TicketSystemUnavailable("ticket update failed")
        self.updates.append((ref.number, outcome))

    def factory(self) -> Callable[[Any, Any], FakeServiceNow]:
        return lambda tenant_repo, ctx: self


class FakeTransport:
    """Records requests and answers them with ``handler(method, url, headers, body) -> (status, json)``."""

    def __init__(self, handler: Callable[[str, str, dict, Any], tuple[int, Any]] | None = None) -> None:
        self.handler = handler or (lambda method, url, headers, body: (200, {"result": []}))
        self.requests: list[tuple[str, str, dict, Any]] = []

    def request(self, method: str, url: str, headers: dict[str, str], body: Any) -> tuple[int, Any]:
        self.requests.append((method, url, dict(headers), body))
        return self.handler(method, url, headers, body)
