from __future__ import annotations

import pytest
from pydantic import ValidationError

from dpe_obs.sre.management import AlertRuleSpec, AnomalyJobSpec, _ID_RE
from dpe_obs.sre.slo import parse_window


def test_sre_id_regex_rejects_trailing_newline() -> None:
    assert _ID_RE.match("rule-1")
    assert _ID_RE.match("rule-1\n") is None


def test_parse_window_rejects_trailing_newline() -> None:
    parse_window("30d")
    with pytest.raises(ValueError):
        parse_window("30d\n")


def test_spec_window_patterns_reject_trailing_newline() -> None:
    AlertRuleSpec(id="r1", name="n", metric="m", threshold=1.0, window="5m")
    AnomalyJobSpec(id="j1", metric="m", bucket_span="15m")
    with pytest.raises(ValidationError):
        AlertRuleSpec(id="r1", name="n", metric="m", threshold=1.0, window="5m\n")
    with pytest.raises(ValidationError):
        AnomalyJobSpec(id="j1", metric="m", bucket_span="15m\n")
