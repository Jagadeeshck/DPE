"""ServiceNow Table API client. All I/O goes through an injected ``Transport``; the token is fetched per call."""

from __future__ import annotations
import http.client
import json
import re
import socket
import ssl
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from urllib.parse import quote, urlsplit
from dpe_api.governance.servicenow.hosts import address_blocked, host_allowed
from dpe_api.governance.servicenow.mapping import ServiceNowMapping
from dpe_api.governance.servicenow.models import ChangeOutcome, TicketRef, TicketState
from dpe_api.governance.servicenow.package import ImplementationPackage
from dpe_store.models import ChangeRequestKind

TABLE_PATH = "/api/now/table/change_request"
_NUMBER = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
TIMEOUT_SECONDS = 10


class TicketSystemUnavailable(Exception):
    """The ticket system could not be reached or refused the credentials. Messages never carry a token."""


class TicketClient(Protocol):
    def create_change(self, pkg: ImplementationPackage, kind: ChangeRequestKind | str = ...) -> TicketRef: ...
    def get_change(self, ref: TicketRef) -> TicketState | None: ...
    def update_change(self, ref: TicketRef, outcome: ChangeOutcome) -> None: ...


class Transport(Protocol):
    def request(
        self, method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> tuple[int, Any]: ...


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Resolves the host itself, refuses non-global addresses and connects to the checked address.

    The certificate is still verified against the original host name. Checking at connect time (not only when the
    integration is saved) closes DNS rebinding.
    """

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        addresses = [info[4][0] for info in infos]
        if not addresses or any(address_blocked(a) for a in addresses):
            raise OSError("ticket system address is not allowed")
        sock = socket.create_connection((addresses[0], self.port), self.timeout)
        self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)


class SafeHttpsTransport:
    """Default transport: https only, host re-checked, addresses checked on connect, redirects never followed."""

    def __init__(self, allowlist: tuple[str, ...] | None = None) -> None:
        self.allowlist = allowlist

    def request(self, method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None) -> tuple[int, Any]:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or not host_allowed(parts.hostname, self.allowlist):
            raise OSError("ticket system host is not allowed")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        connection = _PinnedHTTPSConnection(parts.hostname, parts.port or 443, timeout=TIMEOUT_SECONDS)
        try:
            connection.request(method, parts.path + (f"?{parts.query}" if parts.query else ""), data, headers)
            response = connection.getresponse()
            return response.status, _parse(response.read())  # a 3xx answer is returned as is, never followed
        except http.client.HTTPException as exc:
            raise OSError(type(exc).__name__) from None
        finally:
            connection.close()


def _parse(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return {}


def parse_servicenow_time(value: Any) -> datetime | None:
    """ServiceNow stores UTC as ``YYYY-MM-DD HH:MM:SS``; ISO 8601 is accepted too."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class ServiceNowTableClient:
    def __init__(
        self,
        base_url: str,
        token_provider: Callable[[], str],
        transport: Transport,
        mapping: ServiceNowMapping | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token_provider = token_provider
        self._transport = transport
        self.mapping = mapping or ServiceNowMapping()

    # Transport ----------------------------------------------------------------------------------------------
    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            token = self._token_provider()
        except Exception:  # the cause may name the secret backend; keep it out of the message
            raise TicketSystemUnavailable("ticket system credentials could not be resolved") from None
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}
        try:
            status, payload = self._transport.request(method, self.base_url + path, headers, body)
        except (OSError, TimeoutError):
            raise TicketSystemUnavailable("ticket system is unreachable") from None
        if status == 404:
            return None
        if status >= 300:
            raise TicketSystemUnavailable(f"ticket system answered HTTP {status}")
        return payload

    def _lookup(self, ref: TicketRef) -> dict[str, Any] | None:
        if not _NUMBER.match(ref.number):
            return None
        query = quote(f"number={ref.number}", safe="")
        payload = self._call("GET", f"{TABLE_PATH}?sysparm_query={query}&sysparm_limit=1")
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, list):
            return result[0] if result and isinstance(result[0], dict) else None
        return result if isinstance(result, dict) else None

    # TicketClient ---------------------------------------------------------------------------------------------
    def create_change(
        self, pkg: ImplementationPackage, kind: ChangeRequestKind | str = ChangeRequestKind.standard
    ) -> TicketRef:
        fields = self.mapping.field_mapping
        body = {
            fields["short_description"]: f"DPE change {pkg.change_request_id}: {pkg.summary}"[:160],
            fields["description"]: pkg.to_markdown(),
            fields["type"]: self.mapping.change_type(kind),
            fields["change_request_id"]: pkg.change_request_id,
        }
        payload = self._call("POST", TABLE_PATH, body)
        result = payload.get("result") if isinstance(payload, dict) else None
        number = result.get("number") if isinstance(result, dict) else None
        if not isinstance(number, str) or not _NUMBER.match(number):
            raise TicketSystemUnavailable("ticket system did not return a change number")
        return TicketRef(number=number)

    def get_change(self, ref: TicketRef) -> TicketState | None:
        row = self._lookup(ref)
        if row is None:
            return None
        fields = self.mapping.field_mapping
        raw_state = row.get(fields["state"])
        if isinstance(raw_state, dict):  # reference or display-value shape
            raw_state = raw_state.get("value")
        # An unknown state fails closed: "new" is never accepted by the gate.
        state = self.mapping.map_state(raw_state) or "new"
        linked = row.get(fields["change_request_id"])
        return TicketState(
            state=state,
            planned_start=parse_servicenow_time(row.get(fields["planned_start"])),
            planned_end=parse_servicenow_time(row.get(fields["planned_end"])),
            change_request_id=linked if isinstance(linked, str) and linked else None,
        )

    def update_change(self, ref: TicketRef, outcome: ChangeOutcome) -> None:
        row = self._lookup(ref)
        sys_id = row.get("sys_id") if row else None
        if not isinstance(sys_id, str) or not re.match(r"^[A-Za-z0-9]{1,64}\Z", sys_id):
            raise TicketSystemUnavailable("ticket was not found")
        fields = self.mapping.field_mapping
        notes = outcome.summary + (f"\nEvidence: {outcome.evidence_link}" if outcome.evidence_link else "")
        body = {
            fields["close_code"]: "successful" if outcome.status == "applied" else "unsuccessful",
            fields["close_notes"]: outcome.summary,
            fields["work_notes"]: notes,
        }
        self._call("PATCH", f"{TABLE_PATH}/{sys_id}", body)
