from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from hypothesis import given, settings, strategies as st

from dpe.secrets import SecretResolver
from dpe.tenancy import Role, TenantContext
from dpe_obs.delivery import DeliveryEvent, DeliveryWebhookIngestor, compute_dora, correlate
from dpe_obs.delivery.webhook import sign_body, verify_signature
from dpe_obs.models import TimeRange
from dpe_store.models import SecretRef

BASE = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
TENANT = "aaaaaaaa-0000-4000-8000-000000000001"
CTX = TenantContext(tenant_id=TENANT, user_id="u1", role=Role.builder)


# --- Property 35 -----------------------------------------------------------------------------------------------

@st.composite
def delivery_events(draw):
    status = draw(st.sampled_from(["succeeded", "failed", "cancelled", "running"]))
    kind = draw(st.sampled_from(["pipeline", "deployment"]))
    production = draw(st.booleans())
    finished = BASE + timedelta(minutes=draw(st.integers(-3000, 300)))
    commit = draw(st.one_of(st.none(), st.integers(1, 5000).map(lambda m: finished - timedelta(minutes=m))))
    return DeliveryEvent(
        source="github", kind=kind, run_id=str(draw(st.integers(0, 10**9))), project_id="orders",
        environment_id="production" if production else "staging",
        environment_type="production" if production else "other", status=status,
        started_at=finished - timedelta(minutes=1), finished_at=None if status == "running" else finished,
        commit_time=commit,
    )


@settings(max_examples=100, deadline=None)
@given(events=st.lists(delivery_events(), max_size=25), range_minutes=st.integers(0, 4000))
def test_property_35_dora_metrics_are_consistent_with_events(events, range_minutes):
    # Feature: dpe-multitenant-platform, Property 35: DORA metrics are consistent with events
    window = TimeRange(start=BASE - timedelta(minutes=range_minutes), end=BASE)
    result = compute_dora(events, window)
    in_range = [e for e in events if e.event_time is not None and window.start <= e.event_time <= window.end]
    if range_minutes == 0 or not in_range:
        assert result.status == "no_data"
        assert result.deployment_frequency_per_day is None and result.change_failure_rate is None
        return
    assert result.status == "ok"
    changes = [e for e in in_range if e.kind == "deployment" and e.environment_type == "production"
               and e.finished_at is not None and e.status in ("succeeded", "failed")]
    succeeded = [e for e in changes if e.status == "succeeded"]
    if not changes:
        assert result.change_failure_rate is None and result.deployment_frequency_per_day is None
        return
    assert 0.0 <= result.change_failure_rate <= 1.0
    assert result.change_failure_rate == (len(changes) - len(succeeded)) / len(changes)
    assert abs(result.deployment_frequency_per_day - len(succeeded) / (range_minutes / 1440.0)) < 1e-9


@settings(max_examples=100, deadline=None)
@given(range_minutes=st.integers(0, 4000))
def test_property_35_empty_event_set_is_no_data_not_zero(range_minutes):
    # Feature: dpe-multitenant-platform, Property 35: DORA metrics are consistent with events
    result = compute_dora([], TimeRange(start=BASE - timedelta(minutes=range_minutes), end=BASE))
    assert result.status == "no_data"
    assert result.change_failure_rate is None and result.deployment_frequency_per_day is None


# --- Property 36 -----------------------------------------------------------------------------------------------

@settings(max_examples=100, deadline=None)
@given(
    window_minutes=st.integers(0, 120),
    resource=st.sampled_from(["res-1", "res-2"]),
    specs=st.lists(
        st.tuples(st.sampled_from(["res-1", "res-2", None]), st.one_of(st.none(), st.integers(-60, 240))),
        max_size=20),
)
def test_property_36_correlation_window(window_minutes, resource, specs):
    # Feature: dpe-multitenant-platform, Property 36: Delivery correlation window
    opened = BASE
    window = timedelta(minutes=window_minutes)
    events = []
    for index, (rid, minutes_before) in enumerate(specs):
        finished = None if minutes_before is None else opened - timedelta(minutes=minutes_before)
        events.append(DeliveryEvent(
            source="github", kind="deployment", run_id=str(index), project_id="orders", status="succeeded",
            resource_id=rid, started_at=opened - timedelta(minutes=300), finished_at=finished))
    expected = {
        e.run_id for e, (rid, minutes_before) in zip(events, specs)
        if rid == resource and minutes_before is not None and 0 <= minutes_before <= window_minutes
    }
    assert {e.run_id for e in correlate(resource, opened, events, window)} == expected


# --- Property 37 -----------------------------------------------------------------------------------------------

class _Backend:
    def __init__(self, value: str):
        self.value = value

    def fetch(self, name: str) -> str:
        return self.value


class _Indexer:
    def __init__(self):
        self.items: list[Any] = []

    def index(self, index, document, doc_id):
        self.items.append((index, document, doc_id))


class _Audit:
    def __init__(self):
        self.events: list[Any] = []

    def append(self, action, resource_type, resource_id, metadata):
        self.events.append((action, resource_type, resource_id, metadata))


def _ingestor(key: str):
    indexer, audit = _Indexer(), _Audit()
    ref = SecretRef(backend="aws-secretsmanager", name="hooks/delivery", scope=TENANT)
    resolver = SecretResolver({"aws-secretsmanager": _Backend(key)})
    ingestor = DeliveryWebhookIngestor(resolver, indexer, lambda c: audit, lambda c: ref, clock=lambda: BASE)
    return ingestor, indexer, audit


def _payload(run_id: int, name: str) -> bytes:
    return json.dumps({
        "workflow_run": {"id": run_id, "name": name, "head_branch": "main", "head_sha": "abc", "status": "completed",
                         "conclusion": "success", "run_started_at": "2025-03-10T10:00:00Z",
                         "updated_at": "2025-03-10T10:05:00Z"},
        "repository": {"full_name": "acme/orders"},
    }).encode()


KEYS = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_", min_size=8,
               max_size=40).map(lambda text: "key-" + text)
NAMES = st.text(alphabet="abcdefghijklmnopqrstuvwxyz -", min_size=1, max_size=30)


def _assert_rejected(outcome, indexer, audit, signature, key):
    assert outcome.status_code == 401 and not outcome.accepted
    assert indexer.items == []
    assert [e[0] for e in audit.events] == ["security.webhook.rejected"]
    dump = repr(audit.events)
    assert signature not in dump and key not in dump


@settings(max_examples=100, deadline=None)
@given(key=KEYS, run_id=st.integers(1, 10**9), name=NAMES, position=st.integers(0, 10**6),
       other_key=KEYS, flip=st.integers(1, 255))
def test_property_37_webhook_accepted_iff_signature_equals_hmac(key, run_id, name, position, other_key, flip):
    # Feature: dpe-multitenant-platform, Property 37: Webhook signature verification
    body = _payload(run_id, name)
    signature = sign_body(key, body)
    assert verify_signature(key, body, signature)

    ingestor, indexer, audit = _ingestor(key)
    outcome = ingestor.handle(CTX, "github", body, {"X-DPE-Signature": signature})
    assert outcome.status_code == 202 and outcome.accepted and len(indexer.items) == 1 and audit.events == []

    # Any change to the payload (one byte flipped) is rejected.
    changed = bytearray(body)
    changed[position % len(changed)] ^= flip
    ingestor, indexer, audit = _ingestor(key)
    outcome = ingestor.handle(CTX, "github", bytes(changed), {"X-DPE-Signature": signature})
    _assert_rejected(outcome, indexer, audit, signature, key)

    # Any change to the signature (one character replaced, or a different key) is rejected.
    index = position % len(signature)
    replacement = "0" if signature[index] != "0" else "1"
    tampered = signature[:index] + replacement + signature[index + 1:]
    ingestor, indexer, audit = _ingestor(key)
    outcome = ingestor.handle(CTX, "github", body, {"X-DPE-Signature": tampered})
    _assert_rejected(outcome, indexer, audit, tampered, key)

    if other_key != key:
        wrong = sign_body(other_key, body)
        ingestor, indexer, audit = _ingestor(key)
        outcome = ingestor.handle(CTX, "github", body, {"X-DPE-Signature": wrong})
        _assert_rejected(outcome, indexer, audit, wrong, key)
