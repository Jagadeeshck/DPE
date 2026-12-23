"""ISO 8601 durations for access requests: ``PnW``, ``PnD`` and ``PTnHnMnS`` and combinations.

Months and years are rejected because their length is ambiguous. The duration must be greater than zero.
"""
from __future__ import annotations

import re
from datetime import timedelta

_PATTERN = re.compile(
    r"^P(?:(?P<weeks>\d{1,6})W)?(?:(?P<days>\d{1,6})D)?"
    r"(?:T(?:(?P<hours>\d{1,6})H)?(?:(?P<minutes>\d{1,6})M)?(?:(?P<seconds>\d{1,6})S)?)?\Z"
)
MAX_DURATION = timedelta(days=366)


def parse_duration(value: str) -> timedelta:
    """Parse ``value``. Raises ValueError for anything else, including months, years, zero and over 366 days."""
    if not isinstance(value, str):
        raise ValueError("duration must be a string")
    text = value.strip().upper()
    if "Y" in text or ("M" in text and "T" not in text):
        raise ValueError("years and months are not supported, use weeks, days, hours, minutes or seconds")
    match = _PATTERN.match(text)
    if match is None or text in {"P", "PT"} or text.endswith("T"):
        raise ValueError("duration must be an ISO 8601 duration such as P7D or PT12H")
    parts = {name: int(number) for name, number in match.groupdict().items() if number is not None}
    delta = timedelta(**parts)
    if delta <= timedelta(0):
        raise ValueError("duration must be greater than zero")
    if delta > MAX_DURATION:
        raise ValueError("duration must not exceed 366 days")
    return delta
