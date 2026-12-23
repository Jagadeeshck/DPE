from __future__ import annotations

from dpe_store.postgres import _IDENT


def test_ident_rejects_trailing_newline() -> None:
    assert _IDENT.match("app_role")
    assert _IDENT.match("app_role\n") is None
