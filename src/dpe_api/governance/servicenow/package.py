"""Implementation package: what a change approver needs to review one change request, in three formats."""

from __future__ import annotations
import csv
import hashlib
import io
import json
from typing import Any
from pydantic import BaseModel, ConfigDict, Field
from dpe.notice import notice, notice_markdown
from dpe.secrets import Redactor

SECTIONS = (
    "summary",
    "blueprint_diff",
    "plan_summary",
    "implementation_steps",
    "rollback_plan",
    "test_evidence",
    "risk",
    "cost",
    "affected_resources",
)
CSV_PACKAGE_COLUMN = "u_dpe_package"
CSV_NOTICE_COLUMN = "u_dpe_notice"
CSV_CHECKSUM_COLUMN = "u_dpe_checksum"
CSV_COLUMNS = (
    "u_change_request_id",
    "u_version",
    "u_summary",
    "u_risk_level",
    "u_estimated_cost",
    "u_affected_resources",
    "u_implementation_steps",
    "u_rollback_plan",
    CSV_PACKAGE_COLUMN,
    CSV_CHECKSUM_COLUMN,
    CSV_NOTICE_COLUMN,
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class BlueprintView(_Frozen):
    version: int
    components: list[dict[str, Any]] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)


class PackageInputs(_Frozen):
    """Everything the builder needs, gathered by the service from the repository."""

    change_request_id: str
    version: int = 1
    environment_name: str
    environment_type: str
    blueprint: BlueprintView
    previous_blueprint: BlueprintView | None = None
    plan_summary: dict[str, Any] = Field(default_factory=dict)
    policy_results: list[dict[str, Any]] = Field(default_factory=list)
    cost_estimate: dict[str, Any] | None = None
    predecessor_environment_name: str | None = None
    predecessor_runs: list[dict[str, Any]] = Field(default_factory=list)
    predecessor_policy_results: list[dict[str, Any]] = Field(default_factory=list)


class ImplementationPackage(_Frozen):
    change_request_id: str
    version: int = Field(ge=1)
    summary: str
    blueprint_diff: dict[str, Any]
    plan_summary: dict[str, Any]
    implementation_steps: list[dict[str, Any]]
    rollback_plan: dict[str, Any]
    test_evidence: dict[str, Any]
    risk: dict[str, Any]
    cost: dict[str, Any]
    affected_resources: list[str]
    notice: str

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def checksum(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    # Formats ---------------------------------------------------------------------------------------------------
    def to_table_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def to_import_csv(self) -> str:
        """One header row and one data row for a ServiceNow import set. ``u_dpe_package`` holds the canonical JSON."""
        cost = self.cost.get("monthly_usd")
        row = {
            "u_change_request_id": self.change_request_id,
            "u_version": str(self.version),
            "u_summary": self.summary,
            "u_risk_level": str(self.risk.get("level", "")),
            "u_estimated_cost": "" if cost is None else str(cost),
            "u_affected_resources": "; ".join(self.affected_resources),
            "u_implementation_steps": "\n".join(f"{s['order']}. {s['description']}" for s in self.implementation_steps),
            "u_rollback_plan": "\n".join(self.rollback_plan.get("steps", [])),
        }
        row = {k: _safe_cell(v) for k, v in row.items()}
        row[CSV_PACKAGE_COLUMN] = self.canonical_json()
        row[CSV_CHECKSUM_COLUMN] = self.checksum()
        row[CSV_NOTICE_COLUMN] = self.notice
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)
        return out.getvalue()

    @classmethod
    def from_import_csv(cls, text: str) -> ImplementationPackage:
        rows = list(csv.DictReader(io.StringIO(text)))
        if len(rows) != 1 or CSV_PACKAGE_COLUMN not in rows[0]:
            raise ValueError("expected one import row with a u_dpe_package column")
        pkg = cls.model_validate_json(rows[0][CSV_PACKAGE_COLUMN])
        if pkg.checksum() != rows[0].get(CSV_CHECKSUM_COLUMN):
            raise ValueError("package checksum does not match")
        return pkg

    def to_markdown(self) -> str:
        lines = [
            f"# Implementation package for change request {self.change_request_id} (v{self.version})",
            "",
            "## Summary",
            self.summary,
            "",
            "## Blueprint diff",
        ]
        diff = self.blueprint_diff
        lines += [
            f"- Version: {diff.get('from_version')} -> {diff.get('to_version')}",
            f"- Added: {_join(diff.get('added'))}",
            f"- Removed: {_join(diff.get('removed'))}",
            "- Changed: " + _join([f"{c['component']} ({', '.join(c['fields'])})" for c in diff.get("changed", [])]),
            f"- Constraints changed: {_join(diff.get('constraints'))}",
            "",
            "## Plan summary",
        ]
        lines += [f"- {k}: {v}" for k, v in self.plan_summary.items()]
        lines += ["", "## Implementation steps"]
        lines += [f"{s['order']}. {s['description']}" for s in self.implementation_steps]
        lines += ["", "## Rollback plan", f"Strategy: {self.rollback_plan.get('strategy')}"]
        lines += [f"- {step}" for step in self.rollback_plan.get("steps", [])]
        lines += ["", "## Test evidence", f"Source environment: {self.test_evidence.get('environment') or 'none'}"]
        lines += [
            f"- Succeeded run {r.get('run_id')} ({r.get('action')} v{r.get('blueprint_version')})"
            for r in self.test_evidence.get("runs", [])
        ]
        lines += [
            f"- Policy {r.get('rule_id')}: {'passed' if r.get('passed') else 'failed'} ({r.get('severity')})"
            for r in self.test_evidence.get("policy_results", [])
        ]
        lines += ["", "## Risk", f"Level: {self.risk.get('level')}"] + [f"- {f}" for f in self.risk.get("factors", [])]
        lines += ["", "## Cost"] + [f"- {k}: {v}" for k, v in self.cost.items()]
        lines += ["", "## Affected resources"] + [f"- {r}" for r in self.affected_resources]
        return "\n".join(lines) + "\n\n" + notice_markdown()


def _join(values: Any) -> str:
    return ", ".join(str(v) for v in values) if values else "none"


def _safe_cell(value: str) -> str:
    """Neutralise spreadsheet formulas in the readable columns."""
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


# Diff -------------------------------------------------------------------------------------------------------
def _component_keys(components: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    keyed: dict[str, dict[str, Any]] = {}
    for component in components:
        base = str(component.get("type", "component"))
        if component.get("name"):
            base = f"{base}:{component['name']}"
        key, n = base, 1
        while key in keyed:
            n += 1
            key = f"{base}#{n}"
        keyed[key] = component
    return keyed


def diff_blueprints(old: BlueprintView | None, new: BlueprintView) -> dict[str, Any]:
    """Components are matched by ``type`` (and ``name`` when present). Everything is sorted or in blueprint order."""
    old_c = _component_keys(old.components) if old else {}
    new_c = _component_keys(new.components)
    changed = []
    for key, component in new_c.items():
        if key in old_c and old_c[key] != component:
            fields = sorted(f for f in set(old_c[key]) | set(component) if old_c[key].get(f) != component.get(f))
            changed.append({"component": key, "fields": fields})
    old_k = old.constraints if old else {}
    constraints = sorted(k for k in set(old_k) | set(new.constraints) if old_k.get(k) != new.constraints.get(k))
    return {
        "from_version": old.version if old else None,
        "to_version": new.version,
        "added": [k for k in new_c if k not in old_c],
        "removed": sorted(k for k in old_c if k not in new_c),
        "changed": changed,
        "constraints": constraints,
    }


# Builder -----------------------------------------------------------------------------------------------------
def _risk(inputs: PackageInputs, diff: dict[str, Any]) -> dict[str, Any]:
    factors, level = [], 0
    if inputs.environment_type == "production":
        factors.append("production environment")
        level = max(level, 1)
    if diff["removed"]:
        factors.append(f"removes {len(diff['removed'])} component(s)")
        level = 2
    failing = sorted({r.get("rule_id", "") for r in inputs.policy_results if not r.get("passed", True)})
    if any(r.get("severity") == "blocking" and not r.get("passed", True) for r in inputs.policy_results):
        factors.append("blocking policy failure: " + ", ".join(failing))
        level = 2
    elif failing:
        factors.append("policy warnings: " + ", ".join(failing))
        level = max(level, 1)
    if diff["from_version"] is None:
        factors.append("first Blueprint version for this environment")
    if len(diff["changed"]) + len(diff["added"]) >= 5:
        factors.append("large change set")
        level = max(level, 1)
    return {"level": ("low", "medium", "high")[level], "factors": factors}


class ImplementationPackageBuilder:
    """Deterministic: the same inputs give the same package. Output is redacted before it is built."""

    def __init__(self, redactor: Redactor | None = None) -> None:
        self.redactor = redactor or Redactor()

    def build(self, inputs: PackageInputs) -> ImplementationPackage:
        diff = diff_blueprints(inputs.previous_blueprint, inputs.blueprint)
        keys = list(_component_keys(inputs.blueprint.components))
        added, changed = set(diff["added"]), {c["component"] for c in diff["changed"]}
        steps = [
            {
                "order": i,
                "phase": "component",
                "description": f"{'Provision' if k in added else 'Update' if k in changed else 'Keep'} {k}",
            }
            for i, k in enumerate(keys, start=1)
        ]
        for phase, text in (
            ("validate", "Validate the approved plan against the policy results"),
            ("apply", f"Apply Blueprint version {inputs.blueprint.version} " f"in {inputs.environment_name}"),
            ("verify", "Verify outputs and health after the apply"),
        ):
            steps.append({"order": len(steps) + 1, "phase": phase, "description": text})
        previous = inputs.previous_blueprint
        if previous is not None:
            rollback = {
                "strategy": "replan_previous",
                "steps": [
                    f"Plan Blueprint version {previous.version} in {inputs.environment_name}",
                    "Approve the plan",
                    f"Apply Blueprint version {previous.version}",
                ],
            }
        else:
            rollback = {
                "strategy": "destroy",
                "steps": [f"Plan a destroy of {inputs.environment_name}", "Approve the destroy", "Run the destroy"],
            }
        evidence = {
            "environment": inputs.predecessor_environment_name,
            "runs": list(inputs.predecessor_runs),
            "policy_results": list(inputs.predecessor_policy_results),
        }
        cost = dict(inputs.cost_estimate or {})
        affected = keys + [k for k in diff["removed"] if k not in keys]
        sections = {
            "summary": (
                f"Apply Blueprint version {inputs.blueprint.version} to {inputs.environment_name} "
                f"({inputs.environment_type}): {len(diff['added'])} added, {len(diff['changed'])} changed, "
                f"{len(diff['removed'])} removed."
            ),
            "blueprint_diff": diff,
            "plan_summary": dict(inputs.plan_summary),
            "implementation_steps": steps,
            "rollback_plan": rollback,
            "test_evidence": evidence,
            "risk": _risk(inputs, diff),
            "cost": cost,
            "affected_resources": affected,
        }
        sections = self.redactor.scrub(json.loads(json.dumps(sections)))
        return ImplementationPackage(
            change_request_id=inputs.change_request_id, version=inputs.version, notice=notice(), **sections
        )
