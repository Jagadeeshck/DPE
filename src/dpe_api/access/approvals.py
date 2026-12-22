"""Pure approval and plan-bound rules for access requests (connector-contract invariants 1 and 3)."""
from __future__ import annotations

import re
from typing import Iterable

from dpe_connectors.models import AccessMode, AccessRequest, AccessScope, GrantPlan
from dpe_store.models_ext import AccessApproval

TENANT_APPROVER = "tenant_approver"
DATA_OWNER = "data_owner"

READ_PRIVILEGES = frozenset({"USAGE", "SELECT"})
WRITE_PRIVILEGES = frozenset({"INSERT", "UPDATE", "DELETE"})
FORBIDDEN_PRIVILEGES = frozenset({"OWNERSHIP", "ACCOUNTADMIN", "MANAGE GRANTS", "ALL", "ALL PRIVILEGES"})
_DATA_PRIVILEGES = frozenset({"SELECT", *WRITE_PRIVILEGES})
_FORBIDDEN_IN_SQL = re.compile(r"\b(OWNERSHIP|ACCOUNTADMIN|SECURITYADMIN|SYSADMIN|MANAGE\s+GRANTS|ALL\s+PRIVILEGES)\b")
_GRANT_PRIVILEGES = re.compile(r"^\s*GRANT\s+(?!ROLE\b)(?P<privileges>.+?)\s+ON\s", re.IGNORECASE)
_QUOTED = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'')
# Object type -> number of path elements.
_PATH_LENGTH = {
    "DATABASE": 1, "ALL SCHEMAS IN DATABASE": 1, "ALL TABLES IN DATABASE": 1, "SCHEMA": 2,
    "ALL TABLES IN SCHEMA": 2, "TABLE": 3, "WAREHOUSE": 1,
}
_USAGE_OBJECTS = frozenset({"DATABASE", "ALL SCHEMAS IN DATABASE", "SCHEMA", "WAREHOUSE"})
_DATA_OBJECTS = frozenset({"ALL TABLES IN DATABASE", "ALL TABLES IN SCHEMA", "TABLE"})


def required_kinds(data_owner: str | None) -> frozenset[str]:
    """Tenant approver always, plus the data owner when the integration defines one."""
    return frozenset({TENANT_APPROVER, DATA_OWNER}) if data_owner else frozenset({TENANT_APPROVER})


def approval_status(required: Iterable[str], approvals: Iterable[AccessApproval]) -> str:
    """``rejected`` when anyone rejected, ``approved`` when every required kind approved, otherwise ``pending``."""
    decided = list(approvals)
    if any(a.decision == "rejected" for a in decided):
        return "rejected"
    approved = {a.kind for a in decided if a.decision == "approved"}
    return "approved" if set(required) <= approved else "pending"


def _inside(object_type: str, path: tuple[str, ...], scope: AccessScope) -> bool:
    databases = set(scope.databases)
    schemas = set(scope.schemas)
    tables = set(scope.tables)
    if object_type == "WAREHOUSE":
        return path[0] in scope.warehouses
    if object_type in ("ALL SCHEMAS IN DATABASE", "ALL TABLES IN DATABASE"):
        return path[0] in databases
    if object_type == "DATABASE":
        return (path[0] in databases or any(d == path[0] for d, _ in schemas)
                or any(d == path[0] for d, _, _ in tables))
    if object_type == "SCHEMA":
        db, schema = path
        return db in databases or (db, schema) in schemas or any((d, s) == (db, schema) for d, s, _ in tables)
    if object_type == "ALL TABLES IN SCHEMA":
        return path[0] in databases or (path[0], path[1]) in schemas
    if object_type == "TABLE":
        return path[0] in databases or (path[0], path[1]) in schemas or path in tables
    return False


def _statement_violations(plan: GrantPlan, allowed: frozenset[str]) -> list[str]:
    out: list[str] = []
    for index, statement in enumerate(plan.statements):
        bare = _QUOTED.sub('""', statement).upper()
        if _FORBIDDEN_IN_SQL.search(bare):
            out.append(f"statement {index} contains a forbidden privilege or role")
            continue
        match = _GRANT_PRIVILEGES.match(bare)
        if match:
            granted = {p.strip() for p in match.group("privileges").split(",")}
            if not granted <= allowed:
                out.append(f"statement {index} grants a privilege outside the approved mode")
    return out


def check_plan_bounds(request: AccessRequest, plan: GrantPlan) -> list[str]:
    """Violations (empty when the plan is within the approved mode and scope). Used to fail closed before apply."""
    violations: list[str] = []
    if (plan.tenant_id, plan.request_id, plan.platform_id) != (request.tenant_id, request.request_id,
                                                               request.platform_id):
        violations.append("plan does not belong to this request")
    if plan.mode != request.mode:
        violations.append("plan mode differs from the approved mode")
    if plan.scope != request.scope:
        violations.append("plan scope differs from the approved scope")
    allowed = READ_PRIVILEGES | (WRITE_PRIVILEGES if request.mode == AccessMode.write else frozenset())
    for item in plan.privileges:
        privilege = item.privilege.strip().upper()
        object_type = item.object_type.strip().upper()
        label = f"{privilege} on {object_type} {'.'.join(item.path)}"
        if privilege in FORBIDDEN_PRIVILEGES:
            violations.append(f"forbidden privilege: {label}")
        elif privilege not in allowed:
            violations.append(f"privilege outside the approved mode: {label}")
        elif object_type not in _PATH_LENGTH or len(item.path) != _PATH_LENGTH[object_type]:
            violations.append(f"unknown object: {label}")
        elif not ((privilege == "USAGE" and object_type in _USAGE_OBJECTS)
                  or (privilege in _DATA_PRIVILEGES and object_type in _DATA_OBJECTS)):
            violations.append(f"privilege does not fit the object type: {label}")
        elif not _inside(object_type, item.path, request.scope):
            violations.append(f"object outside the approved scope: {label}")
    violations.extend(_statement_violations(plan, allowed))
    return violations
