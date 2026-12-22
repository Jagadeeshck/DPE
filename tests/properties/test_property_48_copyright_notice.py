"""Property 48: the KJC InfoTech copyright notice is present in generated documents."""
from __future__ import annotations

from html import unescape

import pytest
from hypothesis import given, settings, strategies as st

from dpe.notice import FIRST_YEAR, OWNER, PRODUCT, notice, notice_html, notice_markdown

YEARS = st.integers(min_value=FIRST_YEAR, max_value=2200)
BODIES = st.text(max_size=300)


def _expected_years(year: int) -> str:
    return str(year) if year == FIRST_YEAR else f"{FIRST_YEAR}-{year}"


# Feature: dpe-multitenant-platform, Property 48: Copyright notice in generated documents
@settings(max_examples=200)
@given(year=st.one_of(st.none(), YEARS))
def test_every_notice_variant_names_the_owner_the_years_and_the_rights(year):
    plain = notice(year)
    assert plain.startswith("Copyright (c) ") and OWNER in plain and "All rights reserved" in plain
    if year is not None:
        assert _expected_years(year) in plain
    markdown, html = notice_markdown(year), notice_html(year)
    assert plain in markdown and PRODUCT in markdown
    assert plain in unescape(html) and OWNER in html and 'class="dpe-notice"' in html
    assert "<script" not in html and html.startswith("<p") and html.endswith("</p>")


# Feature: dpe-multitenant-platform, Property 48: Copyright notice in generated documents
@settings(max_examples=200)
@given(body=BODIES, year=YEARS)
def test_a_document_that_appends_the_footer_carries_the_notice_for_any_body(body, year):
    markdown_document = f"{body}\n\n{notice_markdown(year)}"
    html_document = f"<html><body>{body}{notice_html(year)}</body></html>"
    assert notice(year) in markdown_document
    assert notice(year) in unescape(html_document)
    assert markdown_document.rstrip().endswith("*")


# Feature: dpe-multitenant-platform, Property 48: Copyright notice in generated documents
@settings(max_examples=100)
@given(year=st.integers(min_value=-10, max_value=FIRST_YEAR - 1))
def test_years_before_the_first_release_are_refused_in_every_variant(year):
    for helper in (notice, notice_markdown, notice_html):
        with pytest.raises(ValueError):
            helper(year)


@pytest.mark.skip(reason=(
    "Implementation_Package builder, evidence bundles and handover reports are not in the repo yet "
    "(tasks 10.2, 10.3 and the handover report in 11.x). Another workflow completes this: build each document "
    "type and assert that its output contains notice() (Markdown and HTML variants where applicable). "
    "Task 18.4 stays unmarked until then."
))
def test_generated_packages_evidence_bundles_and_handover_reports_contain_the_notice():
    raise AssertionError("placeholder for the document generators")
