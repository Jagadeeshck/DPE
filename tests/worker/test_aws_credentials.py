"""AWS AssumeRole issuer and the auth_mode dispatcher, with a fake STS client (no boto3, no AWS)."""
from __future__ import annotations

import json
import re
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_worker import (
    AwsAssumeRoleCredentialIssuer, ConnectionModeIssuer, CredentialAccountMismatch, JobCredentials,
    JsonEnvCredentialIssuer, RunLogger, SecretUnavailableError, read_logs,
)
from dpe_worker.aws_credentials import session_name
from aws_world import (
    ACCESS_KEY, EXTERNAL_ID, OTHER_ACCOUNT, ROLE_ARN, SECRET_KEY, SENTINEL, SESSION_TOKEN, FakeSts,
    make_assume_role_world,
)
from worker_world import json_resolver

_NAME = re.compile(r"[A-Za-z0-9_+=,.@-]{2,64}")


def _issue(world, sts=None, run_id="run-0001", resolver=None, ctx=None, verification_id=None, **issuer_kwargs):
    sts = sts or FakeSts()
    factory_calls: list = []

    def factory(region):
        factory_calls.append(region)
        return sts

    issuer = AwsAssumeRoleCredentialIssuer(sts_factory=factory, **issuer_kwargs)
    extra = {"verification_id": verification_id} if verification_id else {}
    result = issuer.issue(world.t, world.account, resolver or json_resolver(EXTERNAL_ID), ctx or world.ctx, run_id,
                          **extra)
    return result, sts, factory_calls


def test_assume_role_is_called_once_with_role_external_id_session_name_and_duration():
    world = make_assume_role_world()
    run_id = "6f1c2d3e-aaaa-bbbb-cccc-111122223333"
    creds, sts, factory_calls = _issue(world, run_id=run_id)
    assert factory_calls == ["eu-west-1"] and len(sts.assume_calls) == 1
    call = sts.assume_calls[0]
    assert call["RoleArn"] == ROLE_ARN and call["ExternalId"] == EXTERNAL_ID and call["DurationSeconds"] == 3600
    assert call["RoleSessionName"] == f"dpe-{world.ctx.tenant_id[:12]}-{run_id[:12]}"
    assert creds.account_id == world.account.id
    assert creds.env == {"AWS_ACCESS_KEY_ID": ACCESS_KEY, "AWS_SECRET_ACCESS_KEY": SECRET_KEY,
                         "AWS_SESSION_TOKEN": SESSION_TOKEN, "AWS_REGION": "eu-west-1",
                         "AWS_DEFAULT_REGION": "eu-west-1", "AWS_EC2_METADATA_DISABLED": "true"}


def test_region_and_flags_are_not_masked_but_credentials_are():
    creds, _, _ = _issue(make_assume_role_world())
    assert sorted(creds.secret_values()) == sorted([ACCESS_KEY, SECRET_KEY, SESSION_TOKEN])
    assert "eu-west-1" not in creds.secret_values() and EXTERNAL_ID not in creds.secret_values()
    assert EXTERNAL_ID not in repr(creds) and SECRET_KEY not in repr(creds)


def test_credentials_without_secret_keys_mask_every_value():
    assert JobCredentials("a", {"X": "one-value", "Y": ""}).secret_values() == ["one-value"]


def test_verification_session_name_when_there_is_no_run():
    world = make_assume_role_world()
    _, sts, _ = _issue(world, run_id=None)
    assert sts.assume_calls[0]["RoleSessionName"] == f"dpe-verify-{world.ctx.tenant_id[:12]}"


def test_verification_session_name_carries_tenant_and_verification_id():
    world = make_assume_role_world()
    _, sts, _ = _issue(world, run_id=None, verification_id="3f2a9c1e-77aa-4b1c-9d0e-123456789abc")
    name = sts.assume_calls[0]["RoleSessionName"]
    assert name == f"dpe-verify-{world.ctx.tenant_id[:12]}-3f2a9c1e-77a"
    assert _NAME.fullmatch(name)


def test_two_verifications_get_different_session_names_and_a_run_keeps_its_name():
    world = make_assume_role_world()
    _, first, _ = _issue(world, run_id=None, verification_id="acct-1")
    _, second, _ = _issue(world, run_id=None, verification_id="acct-2")
    _, run, _ = _issue(world, run_id="run-0001", verification_id="acct-1")
    assert first.assume_calls[0]["RoleSessionName"] != second.assume_calls[0]["RoleSessionName"]
    assert run.assume_calls[0]["RoleSessionName"] == f"dpe-{world.ctx.tenant_id[:12]}-run-0001"


# Feature: dpe-multitenant-platform, Property 30: Account and backend binding
# Property test: session names stay inside the AWS charset and length limits and differ per run
@settings(max_examples=100, deadline=None)
@given(tenant_id=st.text(min_size=1, max_size=80),
       run_ids=st.lists(st.uuids(version=4), min_size=2, max_size=2, unique_by=lambda u: str(u)[:12]))
def test_session_name_charset_length_and_uniqueness_per_run(tenant_id, run_ids):
    first, second = (session_name(tenant_id, str(r)) for r in run_ids)
    assert _NAME.fullmatch(first) and _NAME.fullmatch(second)
    assert first != second
    assert _NAME.fullmatch(session_name(tenant_id, None))


@pytest.mark.parametrize("seconds,kwargs,expected", [
    (None, {}, 3600), ("1200", {}, 1200), ("10", {}, 900), ("999999", {}, 3600),
    (None, {"default_seconds": 1800}, 1800), ("3000", {"default_seconds": 1800, "max_seconds": 2400}, 2400),
])
def test_duration_is_clamped(seconds, kwargs, expected):
    world = make_assume_role_world({"session_seconds": seconds} if seconds else None)
    _, sts, _ = _issue(world, **kwargs)
    assert sts.assume_calls[0]["DurationSeconds"] == expected


def test_a_session_seconds_that_is_not_a_number_is_refused_before_sts():
    world = make_assume_role_world({"session_seconds": "soon"})
    with pytest.raises(SecretUnavailableError):
        _issue(world)


def test_a_reference_for_another_tenant_is_refused_and_sts_is_not_called():
    world = make_assume_role_world()
    other = TenantContext(tenant_id="other-tenant", user_id="u", role=Role.admin, tenant_status=TenantStatus.active)
    sts = FakeSts()
    with pytest.raises(SecretUnavailableError) as caught:
        _issue(world, sts=sts, ctx=other)
    assert sts.assume_calls == [] and EXTERNAL_ID not in str(caught.value)


def test_role_in_another_account_is_a_credential_account_mismatch_before_any_call():
    world = make_assume_role_world({"role_arn": f"arn:aws:iam::{OTHER_ACCOUNT}:role/dpe-deployer"})
    sts = FakeSts()
    with pytest.raises(CredentialAccountMismatch) as caught:
        _issue(world, sts=sts)
    assert sts.assume_calls == [] and OTHER_ACCOUNT not in str(caught.value)


@pytest.mark.parametrize("metadata", [{"role_arn": "not-an-arn"}, {"role_arn": ""},
                                      {"role_arn": f"arn:aws:iam::{OTHER_ACCOUNT}:user/someone"},
                                      {"region": "somewhere nice"}])
def test_missing_or_malformed_role_metadata_is_secret_unavailable(metadata):
    with pytest.raises(SecretUnavailableError):
        _issue(make_assume_role_world(metadata))


def test_sts_error_text_never_reaches_the_error_or_its_chain():
    world = make_assume_role_world()
    sts = FakeSts(error=RuntimeError(f"AccessDenied for {SENTINEL} {ROLE_ARN}"))
    with pytest.raises(SecretUnavailableError) as caught:
        _issue(world, sts=sts)
    error = caught.value
    assert SENTINEL not in str(error) and SENTINEL not in repr(error) and ROLE_ARN not in str(error)
    assert error.__cause__ is None and error.__suppress_context__ is True
    assert "/ext-id" in str(error)


def test_missing_boto3_is_secret_unavailable_with_a_clear_reason(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    world = make_assume_role_world()
    with pytest.raises(SecretUnavailableError) as caught:
        AwsAssumeRoleCredentialIssuer().issue(world.t, world.account, json_resolver(EXTERNAL_ID), world.ctx, "run-1")
    assert "boto3" in str(caught.value) and EXTERNAL_ID not in str(caught.value)


def test_credential_values_and_external_id_stay_out_of_a_scrubbed_run_log():
    world = make_assume_role_world()
    creds, _, _ = _issue(world)
    run = world.new_run()
    logger = RunLogger(world.t, run.id, Redactor().fork(creds.secret_values()))
    for value in (*creds.env.values(), EXTERNAL_ID):
        logger.log("info", f"debug value {value}", detail=value)
    logger.log("info", json.dumps(dict(creds.env)), env=dict(creds.env))
    text = json.dumps([(r.message, r.fields) for r in read_logs(world.t, run.id)], default=str)
    for value in (ACCESS_KEY, SECRET_KEY, SESSION_TOKEN):
        assert value not in text
    assert "eu-west-1" in text


class _Recorder:
    def __init__(self) -> None:
        self.run_ids: list = []

    def issue(self, tenant_repo, account, resolver, ctx, run_id=None):
        self.run_ids.append(run_id)
        return JobCredentials(account.id, {"X": "value-1234"})


def test_mode_issuer_dispatches_by_auth_mode_and_forwards_the_run_id():
    world = make_assume_role_world()
    recorder = _Recorder()
    issuer = ConnectionModeIssuer({"json_env": JsonEnvCredentialIssuer(), "aws_assume_role": recorder})
    assert issuer.issue(world.t, world.account, SecretResolver(), world.ctx, "run-77").env == {"X": "value-1234"}
    assert recorder.run_ids == ["run-77"]


def test_mode_issuer_defaults_to_json_env_and_refuses_unknown_modes():
    plain = make_assume_role_world({"auth_mode": "json_env"})
    resolver = json_resolver({"AWS_ACCESS_KEY_ID": "static-key-1234"})
    issuer = ConnectionModeIssuer({"json_env": JsonEnvCredentialIssuer(), "aws_assume_role": _Recorder()})
    assert issuer.issue(plain.t, plain.account, resolver, plain.ctx, "run-1").env == {
        "AWS_ACCESS_KEY_ID": "static-key-1234"}
    unknown = make_assume_role_world({"auth_mode": "magic"})
    with pytest.raises(SecretUnavailableError) as caught:
        issuer.issue(unknown.t, unknown.account, resolver, unknown.ctx, "run-1")
    assert "unknown auth_mode" in str(caught.value)
