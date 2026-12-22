from __future__ import annotations
import pytest
from dpe.tenancy import ActorType
from dpe_api.policy import PolicySeverity
from dpe_api.policy_engine import RULES_BY_ID, Subject, evaluate, first_blocking, validate_overrides


def _subject(components=None, constraints=None, env="development", actor=ActorType.user) -> Subject:
    return Subject(components or [], constraints or {}, env, actor)


def _failed(results) -> dict[str, str]:
    return {r["rule_id"]: r["severity"] for r in results if not r["passed"]}


def test_default_rule_ids_match_legacy() -> None:
    assert set(RULES_BY_ID) == {"PLAINTEXT_SECRET", "PROD_OBSERVABILITY_REQUIRED", "PLACEHOLDER_NETWORKING",
                                "AGENT_APPLY_REQUIRES_HUMAN_APPROVAL"}


def test_plaintext_secret_blocks_but_refs_pass() -> None:
    bad = _subject([{"type": "relational", "settings": {"admin_password": "unit-test-placeholder"}}])
    assert _failed(evaluate(bad)) == {"PLAINTEXT_SECRET": "blocking"}
    assert first_blocking(evaluate(bad))["remediation"]
    good = _subject([{"type": "relational", "settings": {"admin_password": {"secret_ref": "aws-sm://x"},
                                                         "password_ref": "x"}}])
    assert _failed(evaluate(good)) == {}


def test_production_requires_observability() -> None:
    assert _failed(evaluate(_subject(env="production"))) == {"PROD_OBSERVABILITY_REQUIRED": "blocking"}
    assert _failed(evaluate(_subject(env="production", constraints={"observability": {"enabled": True}}))) == {}
    assert _failed(evaluate(_subject(env="development"))) == {}


def test_placeholder_networking_severity_depends_on_environment() -> None:
    comps = [{"type": "compute", "settings": {"vpc_id": "placeholder-vpc"}}]
    assert _failed(evaluate(_subject(comps)))["PLACEHOLDER_NETWORKING"] == "warning"
    prod = _subject(comps, {"observability": {"enabled": True}}, env="production")
    assert _failed(evaluate(prod))["PLACEHOLDER_NETWORKING"] == "blocking"


def test_agent_actor_finding() -> None:
    assert "AGENT_APPLY_REQUIRES_HUMAN_APPROVAL" in _failed(evaluate(_subject(actor=ActorType.agent)))


def test_tenant_can_raise_severity_but_a_disable_is_ignored() -> None:
    agent = _subject(actor=ActorType.agent)
    raised = evaluate(agent, {"AGENT_APPLY_REQUIRES_HUMAN_APPROVAL": {"severity": PolicySeverity.blocking}})
    assert _failed(raised) == {"AGENT_APPLY_REQUIRES_HUMAN_APPROVAL": "blocking"}
    ignored = evaluate(agent, {"AGENT_APPLY_REQUIRES_HUMAN_APPROVAL": {"enabled": False}})
    assert _failed(ignored) == {"AGENT_APPLY_REQUIRES_HUMAN_APPROVAL": "warning"}
    with pytest.raises(ValueError):
        validate_overrides({"AGENT_APPLY_REQUIRES_HUMAN_APPROVAL": {"enabled": False}})


def test_blocking_rules_cannot_be_loosened() -> None:
    with pytest.raises(ValueError):
        validate_overrides({"PLAINTEXT_SECRET": {"enabled": False}})
    with pytest.raises(ValueError):
        validate_overrides({"PROD_OBSERVABILITY_REQUIRED": {"severity": PolicySeverity.warning}})
    with pytest.raises(ValueError):
        validate_overrides({"PLACEHOLDER_NETWORKING": {"enabled": False}})
    with pytest.raises(ValueError):
        validate_overrides({"NOPE": {}})
    # a disable flag on a non-overridable rule is ignored by evaluate even if it slipped in
    bad = _subject([{"settings": {"admin_password": "unit-test-placeholder"}}])
    assert _failed(evaluate(bad, {"PLAINTEXT_SECRET": {"enabled": False}})) == {"PLAINTEXT_SECRET": "blocking"}
