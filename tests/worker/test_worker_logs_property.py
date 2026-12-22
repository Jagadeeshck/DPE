"""Property 20: run logs round trip, with redaction applied before write."""
from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from dpe.secrets import Redactor
from dpe_store import InMemoryRepository
from dpe_worker import RunLogger, read_logs
from worker_world import make_world

SECRETS = ["SECRETVALUE-alpha-0001", "SECRETVALUE-beta-0002"]
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=40)
_message = st.builds(lambda a, s, b: a + s + b, _text, st.sampled_from(SECRETS + [""]), _text)
_fields = st.dictionaries(st.sampled_from(["step", "detail", "count", "note"]),
                          st.one_of(_message, st.integers(min_value=0, max_value=99)), max_size=3)
_line = st.tuples(st.sampled_from(["debug", "info", "warning", "error"]), _message, _fields)


# Feature: dpe-multitenant-platform, Property 20: Run logs round trip
@settings(max_examples=100, deadline=None)
@given(lines=st.lists(_line, max_size=12))
def test_logs_read_back_in_order_redacted_and_without_registered_values(lines):
    world = make_world(InMemoryRepository())
    run = world.new_run()
    redactor = Redactor(SECRETS)
    logger = RunLogger(world.t, run.id, redactor)
    for level, message, fields in lines:
        logger.log(level, message, **fields)
    stored = read_logs(world.t, run.id)
    assert [r.seq for r in stored] == list(range(1, len(lines) + 1))
    assert [r.level for r in stored] == [level for level, _, _ in lines]
    assert [r.message for r in stored] == [redactor.scrub_text(m) for _, m, _ in lines]
    assert [r.fields for r in stored] == [redactor.scrub(f) if f else {} for _, _, f in lines]
    dump = json.dumps([r.model_dump(mode="json") for r in stored])
    assert not any(secret in dump for secret in SECRETS)
