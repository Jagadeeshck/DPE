"""Role-mapping rule engine. Pure functions: no I/O, no repository, never raises on bad rules.

A rule is a JSON object with exactly one key:

- ``{"all": [rule, ...]}``: every child is true. Needs at least one child that is not ``except``.
- ``{"any": [rule, ...]}``: at least one child is true. An empty list is false.
- ``{"except": rule}``: negation. Valid only as a direct child of ``all``, so a rule can never grant access merely
  because something is absent.
- ``{"field": {"name": <field>, "<operator>": <operand>}}`` with exactly one operator:
  ``equals`` (string), ``in`` (list of strings, field is a string), ``any_of`` (list of strings, field is a string
  or a list that shares an item), ``glob`` (string pattern where ``*`` matches any run of characters).

Field names: ``realm`` (realm name), ``realm_id``, ``subject`` (the verified ``sub``, or the local user id),
``username``, ``email`` and ``claims.<name>``. Comparison is exact and case-sensitive.

Identity fields (``subject``, ``username``, ``email`` and the claims ``sub``, ``preferred_username`` and ``email``)
name a person, and any realm of the tenant can produce any value for them. A rule that uses one must therefore be an
``all`` with a direct ``realm`` or ``realm_id`` condition (``equals`` or ``in``). The API refuses other such rules
with 422 ``mapping_requires_realm``, and ``resolve_roles`` ignores a stored one. A local user's role is the mapping
``local:<username>`` with the rule from ``local_user_rules``: the tenant's native realm id and the user id.
A malformed rule, an unknown key or a nesting deeper than ``MAX_DEPTH`` evaluates to False (fail closed).
"""

from __future__ import annotations
import re
from typing import Any
from dpe.tenancy import Role

MAX_DEPTH = 8
MAX_GLOB_WILDCARDS = 4
MAX_GLOB_LENGTH = 256
SIMPLE_FIELDS = frozenset({"realm", "realm_id", "subject", "username", "email"})
IDENTITY_FIELDS = frozenset(
    {"subject", "username", "email", "claims.sub", "claims.preferred_username", "claims.email"}
)
REALM_FIELDS = frozenset({"realm", "realm_id"})
LOCAL_MAPPING_PREFIX = "local:"
OPERATORS = frozenset({"equals", "in", "any_of", "glob"})
# Ascending privilege. Written here so that this module does not import the authenticators.
ROLE_ORDER: tuple[Role, ...] = (Role.viewer, Role.builder, Role.approver, Role.admin)


def _field_value(name: Any, facts: dict[str, Any]) -> Any:
    if not isinstance(name, str):
        raise ValueError("field name")
    if name in SIMPLE_FIELDS:
        return facts.get(name)
    if name.startswith("claims.") and len(name) > len("claims."):
        claims = facts.get("claims")
        claim_name = name[len("claims.") :]  # noqa: E203
        return claims.get(claim_name) if isinstance(claims, dict) else None
    raise ValueError("unknown field")


def _strings(value: Any) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


def _glob(pattern: str, value: str) -> bool:
    if len(pattern) > MAX_GLOB_LENGTH or pattern.count("*") > MAX_GLOB_WILDCARDS:
        raise ValueError("glob")
    regex = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(regex, value, re.DOTALL) is not None


def _field(spec: Any, facts: dict[str, Any]) -> bool:
    if not isinstance(spec, dict):
        raise ValueError("field spec")
    operators = [k for k in spec if k != "name"]
    if len(operators) != 1 or operators[0] not in OPERATORS:
        raise ValueError("operator")
    operator, operand = operators[0], spec[operators[0]]
    actual = _field_value(spec.get("name"), facts)
    if operator == "equals":
        if not isinstance(operand, str):
            raise ValueError("operand")
        return isinstance(actual, str) and actual == operand
    if operator == "glob":
        if not isinstance(operand, str):
            raise ValueError("operand")
        return isinstance(actual, str) and _glob(operand, actual)
    allowed = _strings(operand)
    if allowed is None:
        raise ValueError("operand")
    if operator == "in":
        return isinstance(actual, str) and actual in allowed
    if isinstance(actual, str):
        actual = [actual]
    return isinstance(actual, list) and any(isinstance(item, str) and item in allowed for item in actual)


def _eval(rule: Any, facts: dict[str, Any], depth: int, under_all: bool = False) -> bool:
    if depth > MAX_DEPTH or not isinstance(rule, dict) or len(rule) != 1:
        raise ValueError("rule")
    ((key, body),) = rule.items()
    if key == "field":
        return _field(body, facts)
    if key == "except":
        if not under_all:
            raise ValueError("except outside all")
        return not _eval(body, facts, depth + 1)
    if key in ("all", "any"):
        if not isinstance(body, list) or not body:
            raise ValueError("children")
        if key == "any":
            return any([_eval(child, facts, depth + 1) for child in body])
        positive = [c for c in body if not (isinstance(c, dict) and set(c) == {"except"})]
        if not positive:
            raise ValueError("all needs a positive condition")
        return all([_eval(child, facts, depth + 1, under_all=True) for child in body])
    raise ValueError("unknown key")


def evaluate_rules(rules: Any, facts: dict[str, Any]) -> bool:
    """True when ``rules`` match ``facts`` (``realm``, ``username``, ``email``, ``claims``). Never raises."""
    try:
        return _eval(rules, facts if isinstance(facts, dict) else {}, 1)
    except Exception:  # malformed rules and unexpected facts both mean no match
        return False


def _field_names(rule: Any, depth: int = 1) -> set[str]:
    """Every field name a rule mentions, at any depth (malformed parts are skipped)."""
    if depth > MAX_DEPTH or not isinstance(rule, dict):
        return set()
    names: set[str] = set()
    for key, body in rule.items():
        if key == "field" and isinstance(body, dict) and isinstance(body.get("name"), str):
            names.add(body["name"])
        elif key == "except":
            names |= _field_names(body, depth + 1)
        elif key in ("all", "any") and isinstance(body, list):
            for child in body:
                names |= _field_names(child, depth + 1)
    return names


def _is_realm_condition(rule: Any) -> bool:
    spec = rule.get("field") if isinstance(rule, dict) and len(rule) == 1 else None
    return (
        isinstance(spec, dict)
        and spec.get("name") in REALM_FIELDS
        and len(spec) == 2
        and ("equals" in spec or "in" in spec)
    )


def requires_realm(rules: Any) -> bool:
    """True when ``rules`` use an identity field without a direct realm condition under a top-level ``all``."""
    if not _field_names(rules) & IDENTITY_FIELDS:
        return False
    children = rules.get("all") if isinstance(rules, dict) and len(rules) == 1 else None
    return not (isinstance(children, list) and any(_is_realm_condition(c) for c in children))


def local_user_rules(realm_id: str, user_id: str) -> dict[str, Any]:
    """The rule of a local user's role mapping: that native realm and that user id, never a user name."""
    return {"all": [{"field": {"name": "realm_id", "equals": realm_id}},
                    {"field": {"name": "subject", "equals": user_id}}]}


def _attr(mapping: Any, name: str) -> Any:
    return mapping.get(name) if isinstance(mapping, dict) else getattr(mapping, name, None)


def resolve_roles(mappings: Any, facts: dict[str, Any]) -> Role | None:
    """The highest role granted by an enabled mapping whose rules match. ``None`` means no access.
    A mapping may be a ``RoleMapping`` or a dict with ``enabled``, ``roles`` and ``rules``."""
    granted: list[Role] = []
    for mapping in mappings or []:
        rules = _attr(mapping, "rules")
        if _attr(mapping, "enabled") is not True or requires_realm(rules) or not evaluate_rules(rules, facts):
            continue
        roles = _attr(mapping, "roles")
        for value in roles if isinstance(roles, list) else []:
            try:
                granted.append(Role(value))
            except ValueError:
                continue
    return max(granted, key=ROLE_ORDER.index) if granted else None


def legacy_group_rules(settings: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Convert the tenant settings ``idp_groups_claim`` and ``idp_group_roles`` to role mappings (one per role)
    whose rule is a group ``any_of``. Entries with an unknown role or a non-string group are dropped, as the old
    ``OidcAuthenticator._role_from_groups`` ignored them."""
    settings = settings or {}
    claim = settings.get("idp_groups_claim") or "groups"
    mapping = settings.get("idp_group_roles")
    by_role: dict[Role, list[str]] = {}
    for group, value in mapping.items() if isinstance(mapping, dict) else []:
        try:
            role = Role(value)
        except (ValueError, TypeError):
            continue
        if isinstance(group, str):
            by_role.setdefault(role, []).append(group)
    return [
        {
            "name": f"legacy-{role.value}",
            "enabled": True,
            "roles": [role.value],
            "rules": {"field": {"name": f"claims.{claim}", "any_of": groups}},
        }
        for role, groups in sorted(by_role.items(), key=lambda kv: ROLE_ORDER.index(kv[0]))
    ]
