from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from dpe_api.access.approvals import (
    DATA_OWNER,
    TENANT_APPROVER,
    approval_status,
    check_plan_bounds,
    required_kinds,
)
from dpe_api.access.duration import parse_duration
from dpe_api.access.policy import AccessSubject, DenyExternalWrite, evaluate_access
from dpe_connectors.models import AccessMode, AccessRequest, AccessScope, PlannedPrivilege
from dpe_connectors.snowflake import SnowflakeConfig, SnowflakeConnector
from dpe_store.models_ext import AccessApproval

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
SCOPE = AccessScope(schemas=(("SALES", "PUBLIC"),), tables=(("MKT", "RAW", "CLICKS"),), warehouses=("WH",))


@pytest.mark.parametrize("text,expected", [
    ("P7D", timedelta(days=7)), ("P2W", timedelta(weeks=2)), ("PT12H", timedelta(hours=12)),
    ("P1DT2H30M", timedelta(days=1, hours=2, minutes=30)), ("PT90S", timedelta(seconds=90)),
    ("p1d", timedelta(days=1)), ("PT5M", timedelta(minutes=5)),
])
def test_parse_duration_accepts_week_day_and_time_forms(text: str, expected: timedelta) -> None:
    assert parse_duration(text) == expected


@pytest.mark.parametrize("text", ["P1M", "P1Y", "P1Y2M", "P0D", "PT0S", "P", "PT", "P1DT", "7D", "", "P-1D", "P1.5D",
                                  "PT1H1D", "P400D", "P1MT5M", "P999999W"])
def test_parse_duration_rejects_months_years_zero_and_bad_text(text: str) -> None:
    with pytest.raises(ValueError):
        parse_duration(text)


def test_parse_duration_rejects_non_strings() -> None:
    with pytest.raises(ValueError):
        parse_duration(7)  # type: ignore[arg-type]


def test_required_kinds_and_status() -> None:
    assert required_kinds(None) == {TENANT_APPROVER}
    assert required_kinds("owner") == {TENANT_APPROVER, DATA_OWNER}

    def approval(kind: str, decision: str) -> AccessApproval:
        return AccessApproval(approver="u", kind=kind, decision=decision, decided_at=NOW)

    only_tenant = required_kinds(None)
    both = required_kinds("owner")
    assert approval_status(only_tenant, []) == "pending"
    assert approval_status(only_tenant, [approval(TENANT_APPROVER, "approved")]) == "approved"
    assert approval_status(both, [approval(TENANT_APPROVER, "approved")]) == "pending"
    assert approval_status(both, [approval(DATA_OWNER, "approved")]) == "pending"
    tenant_ok, owner_ok = approval(TENANT_APPROVER, "approved"), approval(DATA_OWNER, "approved")
    assert approval_status(both, [tenant_ok, owner_ok]) == "approved"
    assert approval_status(both, [tenant_ok, approval(DATA_OWNER, "rejected")]) == "rejected"
    assert approval_status(only_tenant, [approval(TENANT_APPROVER, "rejected")]) == "rejected"


def _plan(mode: AccessMode, scope: AccessScope = SCOPE):
    request = AccessRequest(tenant_id="t-1", request_id="r-1", platform_id="snowflake", mode=mode, scope=scope,
                            expires_at=NOW + timedelta(days=1), principal="SVC_USER")
    connector = SnowflakeConnector(SnowflakeConfig(account="a", admin_user="u"), lambda *_: None)
    return request, connector.plan_grant(request)


@pytest.mark.parametrize("mode", [AccessMode.read, AccessMode.write])
def test_connector_plans_stay_within_bounds(mode: AccessMode) -> None:
    request, plan = _plan(mode)
    assert check_plan_bounds(request, plan) == []


def _with(plan, *extra: PlannedPrivilege, statements: tuple[str, ...] = (), **update):
    return plan.model_copy(update={"privileges": (*plan.privileges, *extra),
                                   "statements": (*plan.statements, *statements), **update})


def test_write_privilege_in_a_read_plan_is_a_violation() -> None:
    request, plan = _plan(AccessMode.read)
    bad = _with(plan, PlannedPrivilege(privilege="INSERT", object_type="TABLE", path=("MKT", "RAW", "CLICKS")))
    assert any("outside the approved mode" in v for v in check_plan_bounds(request, bad))


@pytest.mark.parametrize("privilege", ["OWNERSHIP", "ACCOUNTADMIN", "MANAGE GRANTS", "ALL", "ALL PRIVILEGES"])
def test_forbidden_privileges_are_violations_even_in_write_mode(privilege: str) -> None:
    request, plan = _plan(AccessMode.write)
    bad = _with(plan, PlannedPrivilege(privilege=privilege, object_type="DATABASE", path=("SALES",)))
    assert any("forbidden privilege" in v for v in check_plan_bounds(request, bad))


def test_objects_outside_the_scope_are_violations() -> None:
    request, plan = _plan(AccessMode.read)
    cases = [
        PlannedPrivilege(privilege="SELECT", object_type="TABLE", path=("SALES", "PRIVATE", "SECRETS")),
        PlannedPrivilege(privilege="SELECT", object_type="ALL TABLES IN DATABASE", path=("SALES",)),
        PlannedPrivilege(privilege="SELECT", object_type="ALL TABLES IN SCHEMA", path=("MKT", "RAW")),
        PlannedPrivilege(privilege="USAGE", object_type="WAREHOUSE", path=("OTHER_WH",)),
        PlannedPrivilege(privilege="USAGE", object_type="DATABASE", path=("HR",)),
        PlannedPrivilege(privilege="USAGE", object_type="SCHEMA", path=("SALES", "PRIVATE")),
        PlannedPrivilege(privilege="USAGE", object_type="ALL SCHEMAS IN DATABASE", path=("SALES",)),
    ]
    for item in cases:
        assert any("outside the approved scope" in v for v in check_plan_bounds(request, _with(plan, item))), item


def test_unknown_object_types_and_wrong_path_lengths_are_violations() -> None:
    request, plan = _plan(AccessMode.read)
    for item in (PlannedPrivilege(privilege="SELECT", object_type="STAGE", path=("SALES", "PUBLIC", "S")),
                 PlannedPrivilege(privilege="SELECT", object_type="TABLE", path=("SALES", "PUBLIC")),
                 PlannedPrivilege(privilege="SELECT", object_type="WAREHOUSE", path=("WH",)),
                 PlannedPrivilege(privilege="USAGE", object_type="TABLE", path=("SALES", "PUBLIC", "T"))):
        assert check_plan_bounds(request, _with(plan, item)), item


def test_plan_identity_mode_scope_and_statements_are_checked() -> None:
    request, plan = _plan(AccessMode.read)
    assert check_plan_bounds(request, plan.model_copy(update={"mode": AccessMode.write}))
    assert check_plan_bounds(request, plan.model_copy(update={"request_id": "r-2"}))
    assert check_plan_bounds(request, plan.model_copy(update={"tenant_id": "t-2"}))
    assert check_plan_bounds(request, plan.model_copy(update={"scope": AccessScope(databases=("HR",))}))
    own = _with(plan, statements=('GRANT OWNERSHIP ON DATABASE "SALES" TO ROLE "R"',))
    assert any("forbidden" in v for v in check_plan_bounds(request, own))
    insert = _with(plan, statements=('GRANT INSERT ON TABLE "MKT"."RAW"."CLICKS" TO ROLE "R"',))
    assert any("outside the approved mode" in v for v in check_plan_bounds(request, insert))
    quoted = _with(plan, statements=('GRANT SELECT ON TABLE "MKT"."RAW"."OWNERSHIP" TO ROLE "R"',))
    assert check_plan_bounds(request, quoted) == []


def _subject(**overrides) -> AccessSubject:
    base = dict(platform_id="snowflake", mode=AccessMode.read, scope=SCOPE,
                supported_modes=(AccessMode.read, AccessMode.write), integration_configured=True, production=False,
                external_write_allowed=False)
    base.update(overrides)
    return AccessSubject(**base)


def _failed(results: list[dict]) -> dict[str, str]:
    return {r["rule_id"]: r["severity"] for r in results if not r["passed"]}


def test_policy_rules_and_severities() -> None:
    assert _failed(evaluate_access(_subject())) == {}
    assert _failed(evaluate_access(_subject(integration_configured=False))) == {"ACCESS_INTEGRATION_MISSING": "warning"}
    assert _failed(evaluate_access(_subject(mode=AccessMode.write))) == {"ACCESS_WRITE_MODE": "warning"}
    assert _failed(evaluate_access(_subject(mode=AccessMode.write, production=True))) == {
        "ACCESS_WRITE_MODE": "warning", "ACCESS_WRITE_PRODUCTION": "blocking"}
    assert _failed(evaluate_access(_subject(mode=AccessMode.write, production=True, external_write_allowed=True))
                   ) == {"ACCESS_WRITE_MODE": "warning"}
    assert _failed(evaluate_access(_subject(production=True))) == {}
    unsupported = _subject(supported_modes=(AccessMode.read,), mode=AccessMode.write)
    assert _failed(evaluate_access(unsupported)) == {"ACCESS_MODE_UNSUPPORTED": "blocking",
                                                     "ACCESS_WRITE_MODE": "warning"}
    assert _failed(evaluate_access(_subject(scope=AccessScope(databases=("SALES",))))) == {
        "ACCESS_WIDE_SCOPE": "warning"}
    many = AccessScope(tables=tuple(("D", "S", f"T{i}") for i in range(11)))
    assert _failed(evaluate_access(_subject(scope=many))) == {"ACCESS_WIDE_SCOPE": "warning"}


def test_policy_results_have_the_policy_engine_shape() -> None:
    for result in evaluate_access(_subject(mode=AccessMode.write, production=True)):
        assert {"rule_id", "severity", "passed", "message", "remediation"} <= set(result)
    failing = [r for r in evaluate_access(_subject(mode=AccessMode.write, production=True)) if not r["passed"]]
    assert all(r["message"] and r["remediation"] for r in failing)


def test_default_external_write_policy_denies() -> None:
    assert DenyExternalWrite().allows(None, "snowflake") is False  # type: ignore[arg-type]
