from __future__ import annotations

from dpe_api.governance.routes import _TICKET_NUMBER
from dpe_api.governance.servicenow.client import _NUMBER


def test_ticket_number_patterns_reject_trailing_newline() -> None:
    for pattern in (_TICKET_NUMBER, _NUMBER):
        assert pattern.match("CHG0001")
        assert pattern.match("CHG0001\n") is None
