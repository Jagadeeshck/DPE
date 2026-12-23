"""ServiceNow ticket gate (Property 33), the Table API client and the ticket check on the apply path."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from gov_fakes import FakeServiceNow, FakeTransport
from gov_helpers import apply, approve, audit_actions, create_cr, ctx_for, plan_env, setup_project
from dpe.secrets import SecretResolver
from dpe_api.governance.deps import build_ticket_client_factory
from dpe_api.governance.servicenow.client import ServiceNowTableClient, TicketSystemUnavailable
from dpe_api.governance.servicenow.gate import check_ticket
from dpe_api.governance.servicenow.mapping import ServiceNowMapping
from dpe_api.governance.servicenow.models import CANONICAL_STATES, ChangeOutcome, TicketRef, TicketState
from dpe_api.governance.servicenow.package import ImplementationPackageBuilder, PackageInputs
from dpe_store.models import EnvironmentType

UTC = timezone.utc
STATES = sorted(CANONICAL_STATES)
TERMINAL = {"closed", "cancelled"}
instants = st.datetimes(min_value=datetime(2030, 1, 1), max_value=datetime(2030, 1, 4), timezones=st.just(UTC))


# Feature: dpe-multitenant-platform, Property 33: ServiceNow ticket gate
@settings(max_examples=300, deadline=None)
@given(
    state=st.sampled_from(STATES),
    start=st.none() | instants,
    end=st.none() | instants,
    now=instants,
    ticket_id=st.sampled_from(["cr-1", "cr-2", None]),
    tenant_map=st.none() | st.dictionaries(st.sampled_from(STATES), st.sampled_from(STATES), max_size=5),
)
def test_ticket_is_accepted_only_for_an_approved_in_window_ticket_naming_the_change_request(
    state, start, end, now, ticket_id, tenant_map
) -> None:
    ticket = TicketState(state=state, planned_start=start, planned_end=end, change_request_id=ticket_id)
    mapping = ServiceNowMapping(state_mapping=tenant_map) if tenant_map is not None else None
    result = check_ticket(ticket, "cr-1", now, mapping)
    mapped = state if state in TERMINAL else (tenant_map or {}).get(state, state)
    expected = (
        state not in TERMINAL
        and mapped in {"approved", "scheduled"}
        and start is not None
        and end is not None
        and start <= now <= end
        and ticket_id == "cr-1"
    )
    assert (result.status == "valid") == expected
    assert result.status in ("valid", "invalid")
    if state in TERMINAL:
        assert result.status == "invalid"
    assert result.observed_state == state


@settings(max_examples=100, deadline=None)
@given(state=st.sampled_from(STATES), now=instants)
def test_unreachable_system_is_unverified_and_missing_ticket_invalid(state, now) -> None:
    ticket = TicketState(state=state, planned_start=now, planned_end=now, change_request_id="cr-1")
    assert check_ticket(ticket, "cr-1", now, reachable=False).status == "unverified"
    assert check_ticket(None, "cr-1", now).status == "invalid"


def test_tenant_mapping_cannot_reopen_a_closed_ticket() -> None:
    mapping = ServiceNowMapping(state_mapping={"3": "approved", "closed": "approved", "4": "scheduled"})
    assert mapping.map_state("3") == "closed" and mapping.map_state("closed") == "closed"
    assert mapping.map_state("4") == "cancelled"


# Table API client --------------------------------------------------------------------------------------------
NOW = datetime(2030, 6, 15, 12, 0, tzinfo=UTC)


def _client(handler, token=lambda: "tok-unit-test-value", mapping=None):
    transport = FakeTransport(handler)
    return ServiceNowTableClient("https://acme.service-now.com/", token, transport, mapping), transport


def _package():
    from dpe_api.governance.servicenow.package import BlueprintView

    inputs = PackageInputs(
        change_request_id="cr-1",
        environment_name="prod",
        environment_type="production",
        blueprint=BlueprintView(version=1, components=[{"type": "kafka"}]),
    )
    return ImplementationPackageBuilder().build(inputs)


def test_create_change_request_shape_and_break_glass_type() -> None:
    client, transport = _client(lambda *a: (201, {"result": {"number": "CHG0030001", "sys_id": "abc"}}))
    assert client.create_change(_package()).number == "CHG0030001"
    client.create_change(_package(), "break_glass")
    method, url, headers, body = transport.requests[0]
    assert (method, url) == ("POST", "https://acme.service-now.com/api/now/table/change_request")
    assert headers["Authorization"] == "Bearer tok-unit-test-value"
    assert body["u_dpe_change_request_id"] == "cr-1" and body["type"] == "normal"
    assert "Copyright" in body["description"]
    assert transport.requests[1][3]["type"] == "emergency"


def test_get_change_maps_state_window_and_linked_change_request() -> None:
    row = {
        "number": "CHG1",
        "state": "-2",
        "start_date": "2030-06-15 11:00:00",
        "end_date": "2030-06-15 13:00:00",
        "u_dpe_change_request_id": "cr-1",
    }
    client, transport = _client(lambda *a: (200, {"result": [row]}))
    state = client.get_change(TicketRef(number="CHG1"))
    assert state == TicketState(
        state="scheduled",
        planned_start=NOW - timedelta(hours=1),
        planned_end=NOW + timedelta(hours=1),
        change_request_id="cr-1",
    )
    assert transport.requests[0][0] == "GET" and "sysparm_query=number%3DCHG1" in transport.requests[0][1]
    assert check_ticket(state, "cr-1", NOW).status == "valid"


def test_get_change_uses_tenant_field_and_state_mapping() -> None:
    mapping = ServiceNowMapping({"change_request_id": "u_ref"}, {"7": "approved"})
    row = {"state": "7", "start_date": "2030-06-15 11:00:00", "end_date": "2030-06-15 13:00:00", "u_ref": "cr-9"}
    client, _ = _client(lambda *a: (200, {"result": [row]}), mapping=mapping)
    state = client.get_change(TicketRef(number="CHG1"))
    assert state.state == "approved" and state.change_request_id == "cr-9"


def test_unknown_state_fails_closed_and_missing_ticket_is_none() -> None:
    client, _ = _client(lambda *a: (200, {"result": [{"state": "99"}]}))
    assert client.get_change(TicketRef(number="CHG1")).state == "new"
    client, _ = _client(lambda *a: (200, {"result": []}))
    assert client.get_change(TicketRef(number="CHG1")) is None
    client, transport = _client(lambda *a: (200, {"result": []}))
    assert client.get_change(TicketRef(number="x&sysparm_limit=9")) is None and transport.requests == []


def test_update_change_patches_the_record_found_by_number() -> None:
    def handler(method, url, headers, body):
        return (200, {"result": [{"sys_id": "abc123"}]}) if method == "GET" else (200, {"result": {}})

    client, transport = _client(handler)
    client.update_change(
        TicketRef(number="CHG1"),
        ChangeOutcome(status="failed", summary="apply failed", evidence_link="https://dpe.example/evidence/1"),
    )
    method, url, _, body = transport.requests[1]
    assert (method, url) == ("PATCH", "https://acme.service-now.com/api/now/table/change_request/abc123")
    assert body["close_code"] == "unsuccessful" and "https://dpe.example/evidence/1" in body["work_notes"]


@pytest.mark.parametrize("failure", ["oserror", "timeout", "http500", "http401", "http429"])
def test_transport_failures_are_unavailable_without_leaking_the_token(failure) -> None:
    def handler(*args):
        if failure == "oserror":
            raise OSError("connect failed tok-unit-test-value")
        if failure == "timeout":
            raise TimeoutError("slow")
        return {"http500": 500, "http401": 401, "http429": 429}[failure], {}

    client, _ = _client(handler)
    with pytest.raises(TicketSystemUnavailable) as exc:
        client.get_change(TicketRef(number="CHG1"))
    assert "tok-unit-test-value" not in str(exc.value)


def test_unresolvable_credentials_are_unavailable_without_detail() -> None:
    def token() -> str:
        raise RuntimeError("backend vault.internal refused tok-leak-value")

    client, transport = _client(lambda *a: (200, {}), token=token)
    with pytest.raises(TicketSystemUnavailable) as exc:
        client.get_change(TicketRef(number="CHG1"))
    assert "vault" not in str(exc.value) and "tok-leak" not in str(exc.value) and transport.requests == []


# Apply path ----------------------------------------------------------------------------------------------------
def _integration(world, tenant: str = "a", **extra):
    body = {
        "instance_url": "https://acme.service-now.com",
        "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids[tenant]}/servicenow", "scope": world.tenant_ids[tenant]},
        **extra,
    }
    resp = world.client.put("/v1/integrations/servicenow", json=body, headers=world.headers(tenant))
    assert resp.status_code == 200, resp.text
    return resp


def _prod(world, clock, runner, fake: FakeServiceNow, ticket_ref: str | None = "CHG1"):
    """Production environment with the integration configured, an approved plan and a change request."""
    _integration(world)
    world.services.ticket_client_factory = fake.factory()
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run, **({"ticket_ref": ticket_ref} if ticket_ref else {})).json()
    return env, run, cr


def _ticket(fake, cr, state="approved", start=-1, end=1, cr_id="same", number="CHG1", now=NOW):
    fake.set_ticket(
        number, state, now + timedelta(hours=start), now + timedelta(hours=end), cr["id"] if cr_id == "same" else cr_id
    )


@pytest.mark.parametrize("state", ["approved", "scheduled"])
def test_apply_with_an_approved_or_scheduled_ticket_in_window(world, clock, runner, state) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake)
    _ticket(fake, cr, state)
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 202, resp.text


@pytest.mark.parametrize("state", sorted(CANONICAL_STATES - {"approved", "scheduled"}))
def test_apply_blocked_for_every_other_ticket_state(world, clock, runner, state) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake)
    _ticket(fake, cr, state)
    resp = apply(world, run, change_request_id=cr["id"])
    detail = resp.json()["detail"]
    assert resp.status_code == 409 and detail["code"] == "ticket_invalid" and detail["unmet"] == ["ticket"]
    assert detail["detail"]["observed_state"] == state


@pytest.mark.parametrize(
    "kwargs", [{"start": 1, "end": 2}, {"start": -3, "end": -1}, {"cr_id": "other"}, {"cr_id": None}]
)
def test_apply_blocked_for_a_ticket_outside_its_window_or_for_another_change(world, clock, runner, kwargs) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake)
    _ticket(fake, cr, "approved", **kwargs)
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "ticket_invalid"


def test_apply_blocked_without_a_ticket_when_the_integration_is_configured(world, clock, runner) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake, ticket_ref=None)
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "ticket_invalid"
    assert apply(world, run).json()["detail"]["code"] == "ticket_invalid"


def test_non_production_environments_do_not_need_a_ticket(world, clock, runner) -> None:
    _integration(world)
    world.services.ticket_client_factory = FakeServiceNow().factory()
    ids = setup_project(world, envs=(("dev", EnvironmentType.development),))
    _, run = plan_env(world, ids["project"], ids["envs"]["dev"])
    approve(world, run["id"])
    assert apply(world, run).status_code == 202


def test_unreachable_ticket_system_blocks_apply_but_not_valid_break_glass(world, clock, runner) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake)
    _ticket(fake, cr)
    fake.reachable = False
    blocked = apply(world, run, change_request_id=cr["id"])
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "ticket_unverified"
    assert blocked.json()["detail"]["unmet"] == ["ticket"]
    fake.reachable = True
    assert (
        world.client.get(f"/v1/change-requests/{cr['id']}", headers=world.headers("a")).json()["unmet_conditions"] == []
    )
    fake.reachable = False
    resp = world.client.post(
        f"/v1/change-requests/{cr['id']}/break-glass", json={"reason": "outage"}, headers=world.headers("a")
    )
    assert resp.status_code == 200, resp.text
    assert apply(world, run, change_request_id=cr["id"]).status_code == 202


def test_reads_reuse_a_recent_ticket_check_but_apply_always_checks_live(world, clock, runner) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake)
    _ticket(fake, cr)
    world.services.ticket_cache_seconds = 60.0
    url = f"/v1/change-requests/{cr['id']}"
    before = fake.lookups
    for _ in range(3):
        assert world.client.get(url, headers=world.headers("a", "viewer")).json()["unmet_conditions"] == []
    assert fake.lookups - before == 1
    fake.reachable = False  # the cached display result is served, but the apply gate does not use the cache
    assert world.client.get(url, headers=world.headers("a")).json()["unmet_conditions"] == []
    assert apply(world, run, change_request_id=cr["id"]).json()["detail"]["code"] == "ticket_unverified"


def test_default_factory_resolves_the_token_from_the_secret_ref_inside_the_call(world, clock, runner) -> None:
    secret = "sn-token-unit-test-9f8e7d"
    seen: list[str] = []

    class Backend:
        def fetch(self, name: str) -> str:
            seen.append(name)
            return secret

    resolver = SecretResolver({"aws-secretsmanager": Backend()})
    transport = FakeTransport()
    world.services.ticket_client_factory = build_ticket_client_factory(lambda: resolver, transport)
    _integration(world)
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run, ticket_ref="CHG1").json()

    def handler(method, url, headers, body):
        row = {
            "state": "-2",
            "start_date": "2030-06-15 11:00:00",
            "end_date": "2030-06-15 13:00:00",
            "u_dpe_change_request_id": cr["id"],
        }
        return 200, {"result": [row]}

    transport.handler = handler
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 202, resp.text
    assert set(seen) == {f"dpe/tenants/{world.tenant_ids['a']}/servicenow"}
    assert transport.requests[0][2]["Authorization"] == f"Bearer {secret}"
    assert secret not in resp.text
    repo = world.repo.for_tenant(ctx_for(world))
    assert all(secret not in str(e.metadata) for e in repo.audit.list())
    assert "governance.gate_evaluated" in audit_actions(world)


def test_missing_secret_backend_leaves_the_ticket_unverified(world, clock, runner) -> None:
    world.services.ticket_client_factory = build_ticket_client_factory(lambda: SecretResolver({}), FakeTransport())
    _integration(world)
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    approve(world, run["id"])
    cr = create_cr(world, env, run, ticket_ref="CHG1").json()
    resp = apply(world, run, change_request_id=cr["id"])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "ticket_unverified"


# Integration and ticket routes -----------------------------------------------------------------------------------
def test_integration_route_validates_and_never_returns_a_secret(world) -> None:
    resp = _integration(world, field_mapping={"change_request_id": "u_ref"}, state_mapping={"7": "approved"})
    body = resp.json()
    assert body["instance_url"] == "https://acme.service-now.com" and body["field_mapping"] == {
        "change_request_id": "u_ref"
    }
    assert body["client_ref"]["scope"] == world.tenant_ids["a"] and "secret" not in str(body).lower().replace(
        "aws-secretsmanager", ""
    )
    base = {
        "instance_url": "https://acme.service-now.com",
        "client_ref": {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]},
    }

    def put(**over):
        return world.client.put("/v1/integrations/servicenow", json={**base, **over}, headers=world.headers("a"))

    other = {"backend": "aws-secretsmanager", "name": "n", "scope": world.tenant_ids["b"]}
    assert put(client_ref=other).status_code == 422
    for url in (
        "http://acme.service-now.com",
        "https://user:pw@acme.service-now.com",
        "acme.service-now.com",
        "https://acme.service-now.com/?x=1",
    ):
        assert put(instance_url=url).status_code == 422, url
    assert put(state_mapping={"3": "approved"}).status_code == 422
    assert put(state_mapping={"7": "bogus"}).status_code == 422
    assert put(field_mapping={"nonsense": "x"}).status_code == 422
    assert put(default_change_type="urgent").status_code == 422
    repo_b = world.repo.for_tenant(ctx_for(world, "b"))
    assert repo_b.integrations.get("servicenow") is None


def test_ticket_route_attaches_or_creates_the_ticket(world, clock, runner) -> None:
    fake = FakeServiceNow()
    env, run, cr = _prod(world, clock, runner, fake, ticket_ref=None)
    url = f"/v1/change-requests/{cr['id']}/ticket"
    assert world.client.post(url, json={"ticket_ref": "bad ref!"}, headers=world.headers("a")).status_code == 422
    fake.reachable = False
    unreachable = world.client.post(url, json={}, headers=world.headers("a"))
    assert unreachable.status_code == 409 and unreachable.json()["detail"]["code"] == "ticket_unverified"
    fake.reachable = True
    created = world.client.post(url, json={}, headers=world.headers("a"))
    assert created.status_code == 200 and created.json()["ticket_ref"] == "CHG0000001"
    package, kind = fake.created[0]
    assert package.change_request_id == cr["id"] and str(kind.value) == "standard"
    latest = world.client.get(f"/v1/change-requests/{cr['id']}/package", headers=world.headers("a")).json()
    assert latest["change_request_id"] == cr["id"]
    attached = world.client.post(url, json={"ticket_ref": "CHG42"}, headers=world.headers("a"))
    assert attached.json()["ticket_ref"] == "CHG42"


def test_ticket_route_without_integration_conflicts(world, clock, runner) -> None:
    ids = setup_project(world)
    env = ids["envs"]["env"]
    _, run = plan_env(world, ids["project"], env)
    cr = create_cr(world, env, run).json()
    resp = world.client.post(f"/v1/change-requests/{cr['id']}/ticket", json={}, headers=world.headers("a"))
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "integration_not_configured"
    attached = world.client.post(
        f"/v1/change-requests/{cr['id']}/ticket", json={"ticket_ref": "CHG7"}, headers=world.headers("a")
    )
    assert attached.status_code == 200 and attached.json()["ticket_ref"] == "CHG7"


def test_client_ref_outside_the_tenant_namespace_is_a_422(world) -> None:
    own, other = world.tenant_ids["a"], world.tenant_ids["b"]
    for name in ("n", f"dpe/tenants/{other}/n", f"dpe/tenants/{own}/../{other}/n"):
        ref = {"backend": "aws-secretsmanager", "name": name, "scope": own}
        resp = world.client.put("/v1/integrations/servicenow", headers=world.headers("a"),
                                json={"instance_url": "https://acme.service-now.com", "client_ref": ref})
        assert resp.status_code == 422 and resp.json()["detail"]["rule_id"] == "secret_name_not_in_tenant_namespace"
