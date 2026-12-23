from __future__ import annotations

import uuid

import pytest
from hypothesis import given, settings, strategies as st

from dpe_providers.base import TerraformAdapter
from dpe_providers.contract import RenderContext
from dpe_state import InvalidIdentifierError, state_key, work_dir

triples = st.tuples(st.uuids(), st.uuids(), st.uuids()).map(lambda t: tuple(str(u) for u in t))
runs = st.uuids().map(str)


def _neither_prefix(a: str, b: str) -> bool:
    return not a.startswith(b) and not b.startswith(a)


# Feature: dpe-multitenant-platform, Property 4: Work and state locations are injective per tenant, project, environment
@settings(max_examples=200, deadline=None)
@given(first=triples, second=triples, run_a=runs, run_b=runs)
def test_property_4_locations_are_injective_and_prefix_free(first, second, run_a, run_b) -> None:
    key_a, key_b = state_key(*first), state_key(*second)
    dir_a, dir_b = work_dir(*first, run_a), work_dir(*second, run_b)
    if first != second:
        assert key_a != key_b and _neither_prefix(key_a, key_b)
        assert dir_a != dir_b and _neither_prefix(dir_a, dir_b)
    else:
        assert key_a == key_b
        assert (dir_a == dir_b) == (run_a == run_b)
        if run_a != run_b:
            assert _neither_prefix(dir_a, dir_b)


def test_formats_match_the_contract() -> None:
    t, p, e, r = (str(uuid.uuid4()) for _ in range(4))
    assert state_key(t, p, e) == f"tenants/{t}/projects/{p}/envs/{e}"
    assert work_dir(t, p, e, r) == f"/work/{t}/{p}/{e}/{r}"
    assert work_dir(t, p, e, r, root="/srv/work/") == f"/srv/work/{t}/{p}/{e}/{r}"


def test_state_key_equals_the_terraform_adapter_key() -> None:
    t, p, e = (str(uuid.uuid4()) for _ in range(3))
    assert state_key(t, p, e) == TerraformAdapter.state_key(RenderContext(t, p, e))


_UUID = "a1ed0c30-7a51-421f-bf7c-ba1bb49bd877"  # fixed: parametrize ids must match across xdist workers
BAD_IDS = ["", "..", "a/b", "env-1", "ABCDEF01-0000-0000-0000-000000000000", _UUID.upper(), _UUID + "\n", _UUID + "/",
           _UUID.replace("-", ""), None, 7]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_non_canonical_ids_are_rejected(bad) -> None:
    good = str(uuid.uuid4())
    for args in ((bad, good, good), (good, bad, good), (good, good, bad)):
        with pytest.raises(InvalidIdentifierError):
            state_key(*args)
    with pytest.raises(InvalidIdentifierError):
        work_dir(good, good, good, bad)


@pytest.mark.parametrize("root", ["", "work", "/work/../etc", "/.."])
def test_unsafe_work_root_is_rejected(root) -> None:
    good = str(uuid.uuid4())
    with pytest.raises(InvalidIdentifierError):
        work_dir(good, good, good, good, root=root)
