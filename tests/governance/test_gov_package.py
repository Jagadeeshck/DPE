"""Implementation package: Property 34 (sections and import-set round trip), builder rules and the package routes."""

from __future__ import annotations
import csv
import io
import json
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from gov_helpers import apply, approve, create_cr, ctx_for, plan_env, setup_project
from dpe.notice import notice, notice_markdown
from dpe.secrets import Redactor
from dpe_api.governance.service import GovernanceService
from dpe_api.tenant_state import TenantState
from dpe_api.governance.servicenow.package import (
    CSV_PACKAGE_COLUMN,
    SECTIONS,
    BlueprintView,
    ImplementationPackage,
    ImplementationPackageBuilder,
    PackageInputs,
    diff_blueprints,
)
from dpe_store.models import EnvironmentType

text = st.text(
    alphabet=st.characters(categories=["L", "N", "P", "S", "Z"], exclude_characters="\r") | st.just("\n"), max_size=24
)
component = st.fixed_dictionaries(
    {"type": st.sampled_from(["kafka", "postgres", "opensearch", "s3"])},
    optional={"name": text, "mode": st.sampled_from(["managed", "self"]), "size": st.integers(0, 9)},
)
blueprints = st.builds(
    BlueprintView,
    version=st.integers(1, 9),
    components=st.lists(component, max_size=5),
    constraints=st.dictionaries(
        st.sampled_from(["region", "observability", "tier", "ha"]),
        st.one_of(text, st.integers(), st.booleans()),
        max_size=3,
    ),
)
policy_results = st.lists(
    st.fixed_dictionaries(
        {
            "rule_id": st.sampled_from(["R1", "R2", "R3"]),
            "severity": st.sampled_from(["blocking", "warning"]),
            "passed": st.booleans(),
            "message": text,
        }
    ),
    max_size=4,
)
runs = st.lists(
    st.fixed_dictionaries(
        {"run_id": text, "action": st.sampled_from(["plan", "apply"]), "blueprint_version": st.integers(1, 9)}
    ),
    max_size=3,
)
inputs = st.builds(
    PackageInputs,
    change_request_id=text.filter(bool),
    version=st.integers(1, 5),
    environment_name=text,
    environment_type=st.sampled_from(["production", "staging", "development"]),
    blueprint=blueprints,
    previous_blueprint=st.none() | blueprints,
    plan_summary=st.dictionaries(st.sampled_from(["run_id", "status"]), text, max_size=2),
    policy_results=policy_results,
    cost_estimate=st.none() | st.fixed_dictionaries({"currency": st.just("USD"), "monthly_usd": st.integers(0, 10**6)}),
    predecessor_environment_name=st.none() | text,
    predecessor_runs=runs,
    predecessor_policy_results=policy_results,
)


# Feature: dpe-multitenant-platform, Property 34: Implementation package completeness and round trip
@settings(max_examples=200, deadline=None)
@given(data=inputs)
def test_package_has_every_section_and_round_trips_through_the_import_csv(data) -> None:
    pkg = ImplementationPackageBuilder().build(data)
    table = pkg.to_table_json()
    for section in SECTIONS:
        assert section in table and table[section] is not None
    assert pkg.implementation_steps and pkg.rollback_plan["steps"] and "level" in pkg.risk
    assert table["change_request_id"] == data.change_request_id and table["version"] == data.version
    assert ImplementationPackage.from_import_csv(pkg.to_import_csv()) == pkg
    assert table["notice"] == notice() and notice() in pkg.to_import_csv()
    markdown = pkg.to_markdown()
    assert notice() in markdown and markdown.endswith(notice_markdown())
    assert ImplementationPackageBuilder().build(data) == pkg


def _pkg(**over) -> ImplementationPackage:
    base = dict(
        change_request_id="cr-1",
        environment_name="prod",
        environment_type="production",
        blueprint=BlueprintView(version=2, components=[{"type": "kafka"}, {"type": "s3", "name": "logs"}]),
        previous_blueprint=BlueprintView(version=1, components=[{"type": "kafka", "size": 1}]),
    )
    return ImplementationPackageBuilder().build(PackageInputs(**{**base, **over}))


def test_csv_tampering_is_detected() -> None:
    pkg = _pkg()
    rows = list(csv.DictReader(io.StringIO(pkg.to_import_csv())))
    payload = json.loads(rows[0][CSV_PACKAGE_COLUMN])
    payload["summary"] = "changed"
    rows[0][CSV_PACKAGE_COLUMN] = json.dumps(payload)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerow(rows[0])
    with pytest.raises(ValueError):
        ImplementationPackage.from_import_csv(out.getvalue())
    with pytest.raises(ValueError):
        ImplementationPackage.from_import_csv("a,b\n1,2\n")


def test_csv_readable_cells_cannot_start_a_formula() -> None:
    pkg = _pkg(environment_name="=cmd|' /C calc'!A0")
    row = next(csv.DictReader(io.StringIO(pkg.to_import_csv())))
    assert not any(
        v.startswith(("=", "+", "-", "@")) for k, v in row.items() if k != CSV_PACKAGE_COLUMN and k != "u_dpe_checksum"
    )


def test_diff_steps_rollback_and_risk_rules() -> None:
    pkg = _pkg()
    assert pkg.blueprint_diff == {
        "from_version": 1,
        "to_version": 2,
        "added": ["s3:logs"],
        "removed": [],
        "changed": [{"component": "kafka", "fields": ["size"]}],
        "constraints": [],
    }
    assert [s["description"] for s in pkg.implementation_steps][:2] == ["Update kafka", "Provision s3:logs"]
    assert [s["phase"] for s in pkg.implementation_steps][-3:] == ["validate", "apply", "verify"]
    assert pkg.rollback_plan["strategy"] == "replan_previous" and "version 1" in pkg.rollback_plan["steps"][0]
    assert pkg.risk["level"] == "medium" and pkg.affected_resources == ["kafka", "s3:logs"]
    first = _pkg(previous_blueprint=None)
    assert first.rollback_plan["strategy"] == "destroy"
    removal = _pkg(blueprint=BlueprintView(version=2, components=[]))
    assert removal.risk["level"] == "high" and removal.affected_resources == ["kafka"]
    blocked = _pkg(
        policy_results=[{"rule_id": "R9", "severity": "blocking", "passed": False}], environment_type="development"
    )
    assert blocked.risk["level"] == "high"


def test_diff_matches_duplicates_by_position_and_constraints() -> None:
    old = BlueprintView(version=1, components=[{"type": "kafka"}, {"type": "kafka"}], constraints={"a": 1, "b": 2})
    new = BlueprintView(version=2, components=[{"type": "kafka"}], constraints={"a": 1, "b": 3, "c": 1})
    diff = diff_blueprints(old, new)
    assert diff["removed"] == ["kafka#2"] and diff["constraints"] == ["b", "c"]


def test_secret_values_never_reach_the_package() -> None:
    pkg = _pkg(
        blueprint=BlueprintView(version=1, components=[{"type": "db", "admin_password": "hunter2-unit"}]),
        plan_summary={"note": "token=abc123def456 was used"},
    )
    for rendered in (json.dumps(pkg.to_table_json()), pkg.to_import_csv(), pkg.to_markdown()):
        assert "hunter2-unit" not in rendered and "abc123def456" not in rendered


# Routes -----------------------------------------------------------------------------------------------------------
def _cr(world, runner, envs=(("env", EnvironmentType.production),), env="env"):
    ids = setup_project(world, envs=envs)
    env_id = ids["envs"][env]
    _, run = plan_env(world, ids["project"], env_id)
    return ids, env_id, run, create_cr(world, env_id, run).json()


def test_package_routes_build_versions_and_serve_three_formats(world, clock, runner) -> None:
    ids, env, run, cr = _cr(world, runner)
    url = f"/v1/change-requests/{cr['id']}/package"
    assert world.client.get(url, headers=world.headers("a")).status_code == 404
    first = world.client.post(url, headers=world.headers("a"))
    second = world.client.post(url, headers=world.headers("a"))
    assert (first.status_code, first.json()["version"], second.json()["version"]) == (201, 1, 2)
    assert second.json()["package"]["rollback_plan"]["strategy"] == "destroy"
    as_json = world.client.get(url, headers=world.headers("a"))
    assert as_json.status_code == 200 and as_json.json()["version"] == 2 and as_json.json()["notice"] == notice()
    csv_resp = world.client.get(url + "?format=csv", headers=world.headers("a"))
    assert csv_resp.headers["content-type"].startswith("text/csv")
    assert ImplementationPackage.from_import_csv(csv_resp.text).version == 2
    md = world.client.get(url + "?format=md", headers=world.headers("a"))
    assert md.headers["content-type"].startswith("text/markdown") and md.text.endswith(notice_markdown())
    assert world.client.get(url + "?format=xml", headers=world.headers("a")).status_code == 422


def test_a_concurrent_build_cannot_leave_content_and_record_with_different_versions(world, clock, runner) -> None:
    ids, env, run, cr = _cr(world, runner)
    ctx = ctx_for(world)
    tenant_repo = world.repo.for_tenant(ctx)
    service = GovernanceService(world.repo, tenant_repo, ctx, TenantState(), world.services, Redactor())
    record = tenant_repo.change_requests.get(cr["id"])
    assert service.build_package(record).version == 1
    packages, raced = tenant_repo.packages, []
    real_latest = packages.latest

    def stale_once(change_request_id):  # a concurrent build stores version 2 right after this one read version 1
        seen = real_latest(change_request_id)
        if not raced:
            raced.append(True)
            packages.create(change_request_id, {"version": 2}, "other")
        return seen

    packages.latest = stale_once
    stored = service.build_package(record)
    assert raced and stored.version == 3 and stored.content["version"] == 3


def test_package_collects_predecessor_evidence_and_the_applied_version_for_rollback(world, clock, runner) -> None:
    ids = setup_project(world, envs=(("dev", EnvironmentType.development), ("prod", EnvironmentType.production)))
    dev, prod = ids["envs"]["dev"], ids["envs"]["prod"]
    world.client.put(
        f"/v1/projects/{ids['project']}/promotion-path",
        json={"ordered_environment_ids": [dev, prod]},
        headers=world.headers("a"),
    )
    _, dev_run = plan_env(world, ids["project"], dev)
    approve(world, dev_run["id"])
    assert apply(world, dev_run).status_code == 202
    _, prod_run = plan_env(world, ids["project"], prod)
    cr = create_cr(world, prod, prod_run).json()
    pkg = world.client.post(f"/v1/change-requests/{cr['id']}/package", headers=world.headers("a")).json()["package"]
    evidence = pkg["test_evidence"]
    assert evidence["environment"] == "dev" and evidence["runs"]
    assert {r["action"] for r in evidence["runs"]} <= {"plan", "apply"}
    assert any(r["rule_id"] for r in evidence["policy_results"])
