"""Property 10: a run in a terminal status rejects every change, and an illegal move changes nothing."""
from __future__ import annotations

from collections import deque

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dpe_store import ImmutableRecordError, InvalidTransitionError
from dpe_store.models import RUN_TRANSITIONS, TERMINAL_RUN_STATUSES, RunAction, RunStatus

from core_support import BACKENDS, PROPERTY_SETTINGS, json_objects, names, new_ctx, open_repo

# Feature: dpe-multitenant-platform, Property 10: Terminal runs are immutable

TERMINALS = sorted(TERMINAL_RUN_STATUSES, key=lambda s: s.value)


def _route(source: RunStatus, target: RunStatus) -> list[RunStatus] | None:
    """Shortest legal path of statuses from ``source`` to ``target`` (excluding ``source``), or None."""
    queue = deque([(source, [])])
    seen = {source}
    while queue:
        state, path = queue.popleft()
        if state == target:
            return path
        for nxt in sorted(RUN_TRANSITIONS[state], key=lambda s: s.value):
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, path + [nxt]))
    return None


def _assert_unchanged(t, run_id: str, run, events: list) -> None:
    assert t.runs.get(run_id) == run
    assert t.runs.get(run_id).updated_at == run.updated_at
    assert t.audit.list() == events


@pytest.mark.parametrize("backend", BACKENDS)
@PROPERTY_SETTINGS
@given(target=st.sampled_from(TERMINALS), wander=st.lists(st.integers(0, 20), max_size=6),
       action=st.sampled_from(list(RunAction)), error=st.none() | names, outputs=json_objects,
       late_error=names, late_outputs=json_objects)
def test_terminal_runs_reject_every_change_and_illegal_moves_change_nothing(
        backend, target, wander, action, error, outputs, late_error, late_outputs):
    with open_repo(backend) as repo:
        ctx = new_ctx(repo)
        t = repo.for_tenant(ctx)
        project = t.projects.create("p")
        env = t.environments.create(project.id, "e")
        blueprint = t.blueprints.create_version(project.id, env.id, [{"type": "rdbms"}])
        run = t.runs.create(blueprint.id, action)

        # Wander through non-terminal states, probing every illegal move from each one.
        state = RunStatus.queued
        for pick in wander:
            events = t.audit.list()
            for illegal in set(RunStatus) - RUN_TRANSITIONS[state]:
                with pytest.raises(InvalidTransitionError):
                    t.runs.transition(run.id, illegal)
                _assert_unchanged(t, run.id, run, events)
            moves = [s for s in sorted(RUN_TRANSITIONS[state], key=lambda s: s.value)
                     if s not in TERMINAL_RUN_STATUSES]
            if not moves:
                break
            state = moves[pick % len(moves)]
            run = t.runs.transition(run.id, state)
            assert run.status == state

        # Finish in the drawn terminal status, with the drawn error and outputs.
        # Some terminal statuses are unreachable from needs_review (it only leads to succeeded or failed).
        if _route(state, target) is None:
            target = next(s for s in TERMINALS if _route(state, s) is not None)
        route = _route(state, target)
        for step in route[:-1]:
            run = t.runs.transition(run.id, step)
        done = t.runs.transition(run.id, target, error=error, outputs=outputs)
        assert done.status == target and t.runs.get(run.id) == done

        events = t.audit.list()
        for status in RunStatus:
            with pytest.raises(ImmutableRecordError):
                t.runs.transition(run.id, status)
            with pytest.raises(ImmutableRecordError):
                t.runs.transition(run.id, status, error=late_error, outputs=late_outputs)
            _assert_unchanged(t, run.id, done, events)
        for changes in ({"error": late_error}, {"outputs": late_outputs}, {"incident_id": None},
                        {"error": late_error, "outputs": late_outputs}):
            with pytest.raises(ImmutableRecordError):
                t.runs.update(run.id, **changes)
            _assert_unchanged(t, run.id, done, events)
