from __future__ import annotations

import pytest

from dpe_providers.base import _ID_PART, _SETTING_NAME


@pytest.mark.parametrize("pattern,good", [(_ID_PART, "tenant-1"), (_SETTING_NAME, "region_name")])
def test_identifier_patterns_reject_trailing_newline(pattern, good) -> None:
    assert pattern.match(good)
    assert pattern.match(good + "\n") is None
