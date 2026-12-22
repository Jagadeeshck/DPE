"""Hypothesis strategies for access requests. Identifiers are lowercase so they never collide with the fixed
names the hostile connector fakes use (SALES, HR)."""
from __future__ import annotations

from typing import Any

from hypothesis import strategies as st

IDENT = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=8)


@st.composite
def scopes(draw: st.DrawFn) -> dict[str, Any]:
    """A scope with at least one object, in the JSON shape of the API."""
    scope: dict[str, Any] = {
        "databases": draw(st.lists(IDENT, max_size=2, unique=True)),
        "schemas": draw(st.lists(st.tuples(IDENT, IDENT), max_size=2, unique=True)),
        "tables": draw(st.lists(st.tuples(IDENT, IDENT, IDENT), max_size=2, unique=True)),
        "warehouses": draw(st.lists(IDENT, max_size=2, unique=True)),
    }
    if not any(scope.values()):
        scope["warehouses"] = [draw(IDENT)]
    return {k: [list(v) if isinstance(v, tuple) else v for v in items] for k, items in scope.items()}


MODES = st.sampled_from(["read", "write"])
