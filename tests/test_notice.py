import pytest

from dpe.notice import notice, notice_html, notice_markdown


def test_notice_names_owner_and_year():
    assert notice(2026) == "Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software."


def test_notice_uses_year_range_after_first_year():
    assert "2026-2028 KJC InfoTech Limited" in notice(2028)


def test_notice_rejects_year_before_first_year():
    with pytest.raises(ValueError):
        notice(2020)


def test_notice_defaults_to_current_year():
    assert "KJC InfoTech Limited" in notice()


def test_markdown_and_html_variants_contain_notice():
    assert notice(2026) in notice_markdown(2026)
    assert "DPE (Data Platforms Engine)" in notice_markdown(2026)
    html = notice_html(2026)
    assert html.startswith('<p class="dpe-notice">') and "KJC InfoTech Limited" in html


def test_notice_never_claims_open_source():
    assert "open source" not in notice(2026).lower()
