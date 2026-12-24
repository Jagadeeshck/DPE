from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from dpe.secrets import parse_dev_mode


@pytest.mark.parametrize("value, expected", [
    ("true", True), ("TRUE", True), (" True ", True), ("1", True), ("yes", True), ("On", True),
    ("false", False), ("0", False), ("no", False), ("off", False), ("", False), ("maybe", False), ("truee", False),
])
def test_values(value: str, expected: bool) -> None:
    assert parse_dev_mode({"DPE_DEV_MODE": value}) is expected


def test_unset_is_false_and_reads_the_process_environment(monkeypatch) -> None:
    assert parse_dev_mode({}) is False
    monkeypatch.delenv("DPE_DEV_MODE", raising=False)
    assert parse_dev_mode() is False
    monkeypatch.setenv("DPE_DEV_MODE", "yes")
    assert parse_dev_mode() is True


@settings(max_examples=100)
@given(st.text().filter(lambda v: v.strip().lower() not in {"true", "1", "yes", "on"}))
def test_unknown_strings_are_false(value: str) -> None:
    assert parse_dev_mode({"DPE_DEV_MODE": value}) is False
