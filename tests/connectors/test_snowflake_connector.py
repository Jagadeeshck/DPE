from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given, settings, strategies as st
from pydantic import ValidationError

from dpe_connectors.models import AccessGrant, AccessMode, AccessRequest, AccessScope, ConnectorError, HealthState
from dpe_connectors.snowflake import PrivateLinkConfig, SnowflakeConfig, SnowflakeConnector
from dpe_connectors.snowflake.connector import FORBIDDEN_PRIVILEGES, quote_ident

from fakes import FakeResolver, FakeSnowflakeClient, secret_ref

TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
WRITE_PRIVS = {"INSERT", "UPDATE", "DELETE"}

CONFIG = SnowflakeConfig(account="acme", admin_user="DPE_ADMIN")


def make(client: FakeSnowflakeClient | None = None, monitor=None) -> tuple[SnowflakeConnector, FakeSnowflakeClient]:
    client = client or FakeSnowflakeClient()
    return SnowflakeConnector(CONFIG, lambda cfg, secret: client, monitor), client


def req(mode=AccessMode.read, scope=None, principal="TENANT_SVC", request_id="req-1") -> AccessRequest:
    scope = scope or AccessScope(tables=(("SALES", "PUBLIC", "ORDERS"),))
    return AccessRequest(
        tenant_id=TENANT, request_id=request_id, platform_id="snowflake", mode=mode, scope=scope,
        expires_at=NOW + timedelta(days=7), principal=principal,
    )


def test_read_plan_statements() -> None:
    plan = make()[0].plan_grant(req())
    role = f'"DPE_{TENANT}_req-1"'
    assert plan.statements[1:] == (
        f'GRANT USAGE ON DATABASE "SALES" TO ROLE {role}',
        f'GRANT USAGE ON SCHEMA "SALES"."PUBLIC" TO ROLE {role}',
        f'GRANT SELECT ON TABLE "SALES"."PUBLIC"."ORDERS" TO ROLE {role}',
        f'GRANT ROLE {role} TO USER "TENANT_SVC"',
    )
    assert plan.statements[0].startswith(f"CREATE ROLE IF NOT EXISTS {role} COMMENT = '")


def test_write_plan_adds_dml_only_when_requested() -> None:
    plan = make()[0].plan_grant(req(AccessMode.write))
    assert {p.privilege for p in plan.privileges} == {"USAGE", "SELECT"} | WRITE_PRIVS


def test_plan_is_pure_and_secret_free() -> None:
    connector, client = make()
    assert connector.plan_grant(req()) == connector.plan_grant(req())
    assert client.executed == []


def test_identifiers_are_quoted_against_injection() -> None:
    evil = 'X"; DROP DATABASE prod; --'
    scope = AccessScope(databases=(evil,))
    plan = make()[0].plan_grant(req(scope=scope, principal='u" TO ROLE ACCOUNTADMIN; --'))
    assert quote_ident(evil) == '"X""; DROP DATABASE prod; --"'
    assert 'ON DATABASE "X""; DROP DATABASE prod; --"' in plan.statements[1]
    assert all(s.count('"') % 2 == 0 for s in plan.statements)
    with pytest.raises(ConnectorError):
        make()[0].plan_grant(req(scope=AccessScope(databases=("a\nb",))))


def test_role_name_pattern_and_id_validation() -> None:
    assert make()[0].plan_grant(req()).role_name == f"DPE_{TENANT}_req-1"
    with pytest.raises(ValidationError):
        req(request_id="a_b")


names = st.text(
    alphabet=st.characters(min_codepoint=33, max_codepoint=0x24F, blacklist_characters='"\\'), min_size=1, max_size=12
)
scopes = st.builds(
    AccessScope,
    databases=st.lists(names, max_size=2).map(tuple),
    schemas=st.lists(st.tuples(names, names), max_size=2).map(tuple),
    tables=st.lists(st.tuples(names, names, names), max_size=2).map(tuple),
    warehouses=st.lists(names, min_size=1, max_size=2).map(tuple),
)


@settings(max_examples=150)
@given(scopes, st.sampled_from(list(AccessMode)))
def test_plan_stays_within_mode_and_scope(scope: AccessScope, mode: AccessMode) -> None:
    plan = make()[0].plan_grant(req(mode, scope))
    allowed_paths = (
        {(d,) for d in scope.databases} | {(w,) for w in scope.warehouses}
        | {s for s in scope.schemas} | {(s[0],) for s in scope.schemas}
        | {t for t in scope.tables} | {t[:2] for t in scope.tables} | {(t[0],) for t in scope.tables}
    )
    for p in plan.privileges:
        assert p.path in allowed_paths
        assert p.privilege not in FORBIDDEN_PRIVILEGES
        assert p.privilege in {"USAGE", "SELECT"} | WRITE_PRIVS
        if mode == AccessMode.read:
            assert p.privilege not in WRITE_PRIVS
        if p.privilege in {"SELECT"} | WRITE_PRIVS:
            assert p.object_type in {"TABLE", "ALL TABLES IN SCHEMA", "ALL TABLES IN DATABASE"}


def test_out_of_scope_objects_are_not_granted() -> None:
    scope = AccessScope(schemas=(("SALES", "PUBLIC"),), warehouses=("WH1",))
    plan = make()[0].plan_grant(req(AccessMode.write, scope))
    text = "\n".join(plan.statements)
    assert "ALL TABLES IN SCHEMA" in text and '"SALES"."PUBLIC"' in text
    assert "ON DATABASE" in text and "ALL SCHEMAS" not in text
    assert 'GRANT USAGE ON WAREHOUSE "WH1"' in text
    assert "INSERT ON WAREHOUSE" not in text


def test_apply_runs_plan_and_returns_revocable_grant() -> None:
    connector, client = make()
    plan = connector.plan_grant(req(AccessMode.write))
    result = connector.apply_grant(plan, secret_ref(TENANT), FakeResolver())
    assert client.executed == list(plan.statements)
    assert client.closed
    assert result.grant.role_name == plan.role_name
    assert "fake-private-key" not in repr(result)


def test_apply_failure_cleans_up_and_hides_error_text() -> None:
    connector, client = make(FakeSnowflakeClient(fail_on="GRANT SELECT"))
    with pytest.raises(ConnectorError) as exc:
        connector.apply_grant(connector.plan_grant(req()), secret_ref(TENANT), FakeResolver())
    assert exc.value.code == "grant_failed"
    assert "super-secret-value" not in str(exc.value)
    assert client.roles == set()


def test_unresolvable_credential_is_connector_unavailable() -> None:
    connector, client = make()
    with pytest.raises(ConnectorError) as exc:
        connector.apply_grant(connector.plan_grant(req()), secret_ref(TENANT), FakeResolver(fail=True))
    assert exc.value.code == "connector_unavailable"
    assert "fake-private-key" not in str(exc.value)
    assert client.executed == []


def test_other_tenants_credential_is_refused() -> None:
    connector, client = make()
    other = secret_ref("22222222-2222-4222-8222-222222222222")
    with pytest.raises(ConnectorError) as exc:
        connector.apply_grant(connector.plan_grant(req()), other, FakeResolver())
    assert exc.value.code == "connector_unavailable"
    assert client.executed == []


def test_revoke_drops_grants_and_role_and_is_idempotent() -> None:
    connector, client = make()
    result = connector.apply_grant(connector.plan_grant(req(AccessMode.write)), secret_ref(TENANT), FakeResolver())
    client.executed.clear()
    connector.revoke_grant(result.grant, secret_ref(TENANT), FakeResolver())
    assert any(s.startswith("REVOKE INSERT ON TABLE") for s in client.executed)
    assert client.executed[-1].startswith("DROP ROLE IF EXISTS")
    assert client.roles == set()
    client.executed.clear()
    connector.revoke_grant(result.grant, secret_ref(TENANT), FakeResolver())
    assert [s for s in client.executed if s.startswith("REVOKE")] == []
    assert client.roles == set()


def test_revoke_refuses_forged_role_name() -> None:
    connector, client = make()
    grant = connector.apply_grant(connector.plan_grant(req()), secret_ref(TENANT), FakeResolver()).grant
    forged = AccessGrant(**{**grant.model_dump(), "role_name": "ACCOUNTADMIN"})
    with pytest.raises(ConnectorError):
        connector.revoke_grant(forged, secret_ref(TENANT), FakeResolver())


def test_verify_flags_accountadmin() -> None:
    good, _ = make(FakeSnowflakeClient({"SELECT CURRENT_ROLE": [{"ROLE": "DPE_GRANTOR"}]}))
    bad, _ = make(FakeSnowflakeClient({"SELECT CURRENT_ROLE": [{"ROLE": "ACCOUNTADMIN"}]}))
    assert good.verify(secret_ref(TENANT), FakeResolver()).ok
    assert not bad.verify(secret_ref(TENANT), FakeResolver()).ok


def test_telemetry_filters_on_dpe_role_and_tags_tenant() -> None:
    rows = [{"QUERY_ID": "q1", "USER_NAME": "SVC", "QUERY_TYPE": "SELECT", "START_TIME": NOW,
             "TOTAL_ELAPSED_TIME": 42, "EXECUTION_STATUS": "SUCCESS"}]
    monitor = FakeSnowflakeClient({"SELECT QUERY_ID": rows})
    connector, _ = make(monitor=lambda grant: monitor)
    grant = connector.apply_grant(connector.plan_grant(req()), secret_ref(TENANT), FakeResolver()).grant
    events = connector.usage_telemetry(grant, NOW - timedelta(hours=1))
    sql = monitor.executed[-1]
    assert "SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY" in sql and f"ROLE_NAME = 'DPE_{TENANT}_req-1'" in sql
    assert [(e.tenant_id, e.event_id, e.duration_ms) for e in events] == [(TENANT, "q1", 42)]


def test_health_reports_role_presence() -> None:
    monitor = FakeSnowflakeClient()
    connector, client = make(monitor=lambda grant: monitor)
    grant = connector.apply_grant(connector.plan_grant(req()), secret_ref(TENANT), FakeResolver()).grant
    assert connector.health(grant).state == HealthState.degraded
    monitor.roles.add(grant.role_name)
    assert connector.health(grant).state == HealthState.healthy


def test_private_link_is_validated_configuration() -> None:
    PrivateLinkConfig(enabled=True, host="acme.us-east-1.privatelink.snowflakecomputing.com")
    with pytest.raises(ValidationError):
        PrivateLinkConfig(enabled=True, host="acme.snowflakecomputing.com")
    with pytest.raises(ValidationError):
        SnowflakeConfig(account="a", admin_user="u", password="x")  # type: ignore[call-arg]
