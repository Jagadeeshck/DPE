"""Single source of the KJC InfoTech copyright notice used across DPE outputs."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape

OWNER = "KJC InfoTech Limited"
PRODUCT = "DPE (Data Platforms Engine)"
FIRST_YEAR = 2026


def _year_text(year: int | None) -> str:
    current = year if year is not None else datetime.now(timezone.utc).year
    if current < FIRST_YEAR:
        raise ValueError(f"year must be {FIRST_YEAR} or later")
    return str(current) if current == FIRST_YEAR else f"{FIRST_YEAR}-{current}"


def notice(year: int | None = None) -> str:
    """Return the plain-text copyright notice."""
    return f"Copyright (c) {_year_text(year)} {OWNER}. All rights reserved. Proprietary software."


def notice_markdown(year: int | None = None) -> str:
    """Return the notice as a Markdown footer for generated documents."""
    return f"---\n\n*{PRODUCT}. {notice(year)}*\n"


def notice_html(year: int | None = None) -> str:
    """Return the notice as an HTML footer fragment."""
    return f'<p class="dpe-notice">{escape(PRODUCT)}. {escape(notice(year))}</p>'
