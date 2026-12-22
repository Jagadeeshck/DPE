"""Property 47: Elasticsearch version gate."""
from __future__ import annotations

import re

from hypothesis import example, given, settings, strategies as st

from dpe_obs.version import SRE_FEATURES, MIN_VERSION, detect_versions, evaluate_versions, is_supported, parse_version

NUMBER = st.integers(min_value=0, max_value=200)
SUFFIX = st.sampled_from(["", "-SNAPSHOT", "-rc1", "-beta.2", "+build.5"])
PREFIX = st.sampled_from(["", "v", " ", "  v"])
VERSIONS = st.tuples(NUMBER, NUMBER, NUMBER, PREFIX, SUFFIX)


def _text(parts, with_patch: bool = True) -> str:
    major, minor, patch, prefix, suffix = parts
    return f"{prefix}{major}.{minor}" + (f".{patch}" if with_patch else "") + suffix


def _later_than_9_6_0(major: int, minor: int, patch: int) -> bool:
    return (major, minor, patch) >= (9, 6, 0)


# Feature: dpe-multitenant-platform, Property 47: Elasticsearch version gate
@settings(max_examples=300)
@given(parts=VERSIONS)
def test_version_is_supported_iff_9_6_0_or_later(parts):
    major, minor, patch, _, _ = parts
    assert is_supported(_text(parts)) is _later_than_9_6_0(major, minor, patch)
    # Without a patch component the version is read as ``major.minor.0``.
    assert is_supported(_text(parts, with_patch=False)) is _later_than_9_6_0(major, minor, 0)


# Feature: dpe-multitenant-platform, Property 47: Elasticsearch version gate
@settings(max_examples=300)
@given(es=VERSIONS, kibana=VERSIONS)
def test_unsupported_version_disables_the_sre_features(es, kibana):
    es_text, kibana_text = _text(es), _text(kibana)
    status = evaluate_versions(es_text, kibana_text)
    both_supported = _later_than_9_6_0(*es[:3]) and _later_than_9_6_0(*kibana[:3])
    if both_supported:
        assert status.status == "ok" and status.disabled_features == []
        assert all(status.feature_enabled(f) for f in SRE_FEATURES)
    else:
        assert status.status == "unsupported_version"
        assert set(status.disabled_features) == set(SRE_FEATURES)
        assert not any(status.feature_enabled(f) for f in SRE_FEATURES)
    assert (status.elasticsearch_version, status.kibana_version) == (es_text, kibana_text)


# Feature: dpe-multitenant-platform, Property 47: Elasticsearch version gate
@settings(max_examples=300)
@given(text=st.one_of(st.none(), st.text(max_size=30),
                      st.text(alphabet=st.sampled_from(list("v. 0123456789-x")), max_size=12)))
@example("٩.٦.٠")
@example("９.６.０")
@example("")
@example("9")
@example("nine.six")
def test_any_string_is_supported_only_when_it_reads_as_9_6_or_later(text):
    """Strings that are not versions are unsupported. Only ASCII digits count."""
    supported = is_supported(text)
    ascii_form = re.match(r"^\s*v?([0-9]+)\.([0-9]+)", text or "")
    if not ascii_form:
        assert supported is False
        assert evaluate_versions(text, "9.6.0").status == "unsupported_version"
    else:
        assert supported is ((int(ascii_form.group(1)), int(ascii_form.group(2))) >= MIN_VERSION)
        parsed = parse_version(text)
        assert parsed is not None and parsed[:2] == (int(ascii_form.group(1)), int(ascii_form.group(2)))


# Feature: dpe-multitenant-platform, Property 47: Elasticsearch version gate
@settings(max_examples=100)
@given(es=VERSIONS, kibana=VERSIONS)
def test_detected_versions_follow_the_same_gate(es, kibana):
    status = detect_versions(
        lambda: {"version": {"number": _text(es)}}, lambda: {"version": {"number": _text(kibana)}}
    )
    assert status == evaluate_versions(_text(es), _text(kibana))
