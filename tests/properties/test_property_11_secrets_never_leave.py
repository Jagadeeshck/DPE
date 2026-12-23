"""Secrets never leave the system (task 4.3)."""
from __future__ import annotations

import json
import traceback

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import BACKENDS, PROPERTY_SETTINGS, build_app, new_ctx, open_repo, secret_values
from dpe.secrets import (Redactor, SecretBackendUnavailable, SecretResolver, SecretScopeError, SecretValue)
from dpe.tenancy import Role
from dpe_api.dependencies import get_redactor, get_runner
from dpe_api.dependencies import redactor as process_redactor
from dpe_store.models import ConnectionStatus, EnvironmentType, RunAction, SecretRef

# Text a JSON column can store: PostgreSQL rejects the NUL character in jsonb.
json_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=12)
SENSITIVE_KEYS = ["password", "api_token", "secret", "client_secret", "access_key", "private_key", "token"]
SAFE_KEYS = ["items", "meta", "outer", "detail", "rows", "note"]
BACKEND_NAMES = ["aws-secretsmanager", "gcp-secretmanager", "azure-keyvault"]
TENANTS = st.from_regex(r"[a-z0-9]{4,12}", fullmatch=True)


@st.composite
def nested_with_secret(draw):
    """(secret, mapping): the secret sits under a sensitive key, inside arbitrary dict and list nesting."""
    secret = draw(secret_values)
    leaf = st.builds(lambda key: {key: secret}, st.sampled_from(SENSITIVE_KEYS))
    tree = draw(st.recursive(leaf, lambda c: st.one_of(
        st.lists(c, min_size=1, max_size=3),
        st.dictionaries(st.sampled_from(SAFE_KEYS), c, min_size=1, max_size=3)), max_leaves=6))
    return secret, {"payload": tree}


def _dump(events) -> str:
    return json.dumps([e.model_dump(mode="json") for e in events], sort_keys=True)


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values)
def test_secret_value_never_prints(secret):
    value = SecretValue(secret)
    for text in (repr(value), str(value), f"{value}", f"{value!r}", "%s %r" % (value, value), repr([value]),
                 str({"v": value})):
        assert secret not in text
    assert value.reveal() == secret


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, before=st.text(max_size=20), after=st.text(max_size=20))
def test_redactor_masks_registered_values_in_every_output(secret, before, after):
    redactor = Redactor()
    redactor.register(SecretValue(secret))
    text = f"{before} {secret} {after}"
    data = {"note": text, "items": [text, {"deep": [text]}], "pair": (text,), "password": secret}
    assert secret not in redactor.redact_text(text)
    assert secret not in redactor.scrub_text(text)
    for out in (redactor.redact_values(data), redactor.redact_mapping(data), redactor.scrub(data),
                redactor.fork().redact_values(data)):
        assert secret not in json.dumps(out)


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(case=nested_with_secret())
def test_sensitive_keys_are_masked_inside_nested_lists_and_dicts(case):
    secret, mapping = case
    from dpe.secrets import redact_sensitive_mapping
    assert secret not in json.dumps(redact_sensitive_mapping(mapping))
    assert secret not in json.dumps(Redactor().scrub(mapping))
    assert secret not in json.dumps(Redactor().redact_mapping(mapping))


class _Raises:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def fetch(self, name: str) -> str:
        raise self.exc


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, backend=st.sampled_from(BACKEND_NAMES), owner=TENANTS, other=TENANTS,
       make_exc=st.sampled_from([RuntimeError, ValueError, KeyError, PermissionError, OSError]))
def test_resolution_errors_never_contain_the_value(secret, backend, owner, other, make_exc):
    class Ok:
        def fetch(self, name: str) -> str:
            return secret

    ref = SecretRef(backend=backend, name="dpe/unit-test", scope=owner)
    # Scope mismatch is refused even though the backend holds the value.
    resolver = SecretResolver({backend: Ok()})
    with pytest.raises(SecretScopeError) as scope_err:
        resolver.resolve(ref, owner + "-other" if other == owner else other)
    # A backend that fails with the value in its message gives a message without it.
    failing = SecretResolver({backend: _Raises(make_exc(f"cannot read {secret}"))})
    with pytest.raises(SecretBackendUnavailable) as backend_err:
        failing.resolve(ref, owner)
    # A backend that is not configured.
    with pytest.raises(SecretBackendUnavailable) as missing_err:
        SecretResolver({}).resolve(ref, owner)
    for err in (scope_err.value, backend_err.value, missing_err.value):
        assert secret not in str(err) and secret not in repr(err)
        assert secret not in "".join(traceback.format_exception(err))
    # The resolved value itself never prints.
    resolved = resolver.resolve(ref, owner)
    assert secret not in repr(resolved) and secret not in str(resolved)


class _CustomBackendError(Exception):
    """A backend-specific error that prints the value in str() and repr()."""

    def __init__(self, value: str) -> None:
        super().__init__(value)
        self.value = value

    def __str__(self) -> str:
        return f"backend said: {self.value}"

    def __repr__(self) -> str:
        return f"_CustomBackendError({self.value!r})"


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, backend=st.sampled_from(BACKEND_NAMES), owner=TENANTS,
       make_exc=st.sampled_from([SecretBackendUnavailable, SecretScopeError, _CustomBackendError, Exception,
                                 LookupError, ConnectionError, TimeoutError]),
       wrapped=st.booleans())
def test_any_backend_exception_is_replaced_by_a_resolver_owned_error(secret, backend, owner, make_exc, wrapped):
    """The resolver never forwards a backend's own text, not even from SecretBackendUnavailable."""
    exc = make_exc(secret)
    if wrapped:  # the value hides in the cause chain instead of the message
        outer = RuntimeError("backend call failed")
        outer.__cause__ = exc
        exc = outer
    ref = SecretRef(backend=backend, name="dpe/unit-test", scope=owner)
    with pytest.raises(SecretBackendUnavailable) as err:
        SecretResolver({backend: _Raises(exc)}).resolve(ref, owner)
    assert str(err.value) == f"secret backend {backend} could not resolve reference dpe/unit-test"
    assert secret not in str(err.value) and secret not in repr(err.value)
    assert err.value.__cause__ is None and err.value.__suppress_context__
    assert secret not in "".join(traceback.format_exception(err.value))


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(case=nested_with_secret(), action=st.sampled_from(["x.changed", "policy.updated", "run.note"]))
def test_audit_metadata_never_holds_the_value(kind, case, action):
    secret, metadata = case
    with open_repo(kind) as repo:
        ctx = new_ctx(repo)
        tenant_repo = repo.for_tenant(ctx)
        event = tenant_repo.audit.append(action, "thing", "t-1", metadata)
        assert secret not in json.dumps(event.metadata)
        assert secret not in _dump(tenant_repo.audit.list())
        assert tenant_repo.audit.first_broken_link() is None


def _shaped(secret: str, shape: str) -> str:
    """The value as secret-shaped text, which is masked wherever it sits."""
    token = "".join(c for c in secret if c.isalnum())
    return {"kv": f"password={token}", "bearer": f"Authorization: Bearer {token}",
            "ghp": f"ghp_{token}{token}", "aws": f"AKIA{token.upper()[:16].ljust(16, 'A')}"}[shape]


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(secret=secret_values, shape=st.sampled_from(["kv", "bearer", "ghp", "aws"]),
       key=st.sampled_from(SAFE_KEYS), nest=st.sampled_from(["flat", "list", "dict"]))
def test_audit_metadata_masks_secret_shaped_text_under_non_sensitive_keys(kind, secret, shape, key, nest):
    shaped = _shaped(secret, shape)
    sensitive_part = shaped.split("=")[-1].split(" ")[-1]
    leaf = f"context: {shaped} end"
    metadata = {"flat": {key: leaf}, "list": {key: [leaf, {key: [leaf]}]}, "dict": {key: {key: {key: leaf}}}}[nest]
    with open_repo(kind) as repo:
        tenant_repo = repo.for_tenant(new_ctx(repo))
        event = tenant_repo.audit.append("x.changed", "thing", "t-1", metadata)
        stored = tenant_repo.audit.list()
        for dumped in (json.dumps(event.metadata), _dump(stored)):
            assert sensitive_part not in dumped
            assert "[REDACTED]" in dumped
        assert tenant_repo.audit.first_broken_link() is None


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(secret=secret_values, key=st.sampled_from(SAFE_KEYS), before=json_text, after=json_text)
def test_audit_metadata_does_not_depend_on_values_another_tenant_resolved(kind, secret, key, before, after):
    """A value registered on a process-wide redactor (as if resolved for one tenant) must not change what another
    tenant's audit event stores, or the audit trail would confirm guesses of that value."""
    text = f"{before} {secret} {after}"
    metadata = {key: text, "items": [{key: text}]}
    with open_repo(kind) as repo:
        tenant_repo = repo.for_tenant(new_ctx(repo))
        baseline = tenant_repo.audit.append("x.changed", "thing", "t-1", metadata).metadata
        process_redactor.register(SecretValue(secret))
        try:
            event = tenant_repo.audit.append("x.changed", "thing", "t-1", metadata)
        finally:
            process_redactor._values.discard(secret)
        assert event.metadata == baseline
        assert tenant_repo.audit.first_broken_link() is None


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@pytest.mark.parametrize("kind", BACKENDS)
@PROPERTY_SETTINGS
@given(secret=secret_values, key=st.sampled_from(SENSITIVE_KEYS))
def test_repository_mutations_never_audit_the_value(kind, secret, key):
    with open_repo(kind) as repo:
        ctx = new_ctx(repo)
        tenant_repo = repo.for_tenant(ctx)
        project = tenant_repo.projects.create("unit-test-project")
        env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development)
        components = [{"type": "kafka", "mode": "managed", "settings": {key: secret, "items": [{key: secret}]}}]
        blueprint = tenant_repo.blueprints.create_version(project.id, env.id, components, {key: secret})
        ref = SecretRef(backend="aws-secretsmanager", name="dpe/unit-test", scope=ctx.tenant_id)
        conn = tenant_repo.connections.create("aws", "unit-test-conn", ref, {key: secret})
        tenant_repo.connections.set_status(conn.id, ConnectionStatus.active)
        run = tenant_repo.runs.create(blueprint.id, RunAction.plan)
        tenant_repo.runs.update(run.id, outputs={key: secret, "items": [{key: secret}]})
        events = tenant_repo.audit.list()
        assert len(events) >= 6
        assert secret not in _dump(events)
        assert tenant_repo.audit.first_broken_link() is None


# HTTP ------------------------------------------------------------------------------------------------------

class FakeRunner:
    """Returns or raises the secret, so the run path has a value to leak."""

    def __init__(self) -> None:
        self.secret = ""
        self.fail = False

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        if self.fail:
            raise RuntimeError(f"runner failed with {self.secret}")
        return {"outputs": {"db_password": self.secret, "note": f"conn {self.secret}",
                            "rows": [{"api_token": self.secret, "note": self.secret}]}}


@pytest.fixture(scope="module", params=BACKENDS)
def world(request, tmp_path_factory):
    patch = pytest.MonkeyPatch()
    patch.setenv("DPE_WORK_ROOT", str(tmp_path_factory.mktemp("work")))
    with open_repo(request.param) as repo:
        harness = build_app(repo)
        redactor = Redactor()
        runner = FakeRunner()
        harness.app.dependency_overrides[get_redactor] = lambda: redactor
        harness.app.dependency_overrides[get_runner] = lambda: runner
        tenant = harness.add_tenant()
        yield harness, tenant, redactor, runner
    patch.undo()


def _environment(harness, tenant: str):
    """A project and environment bound to an active account, and a repository handle."""
    tenant_repo = harness.repo.for_tenant(harness.ctx(tenant))
    project = tenant_repo.projects.create("unit-test-project")
    ref = SecretRef(backend="aws-secretsmanager", name="dpe/unit-test", scope=tenant)
    conn = tenant_repo.connections.create("aws", "unit-test-conn", ref)
    tenant_repo.connections.set_status(conn.id, ConnectionStatus.active)
    account = tenant_repo.accounts.create("aws", "000000000000", conn.id)
    tenant_repo.accounts.set_status(account.id, ConnectionStatus.active)
    env = tenant_repo.environments.create(project.id, "unit-test-env", EnvironmentType.development,
                                          account_id=account.id)
    return tenant_repo, project.id, env.id


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, key=st.sampled_from(SENSITIVE_KEYS + ["value", "secret_value", "raw_secret"]),
       where=st.sampled_from(["top", "secret_ref", "metadata"]))
def test_connection_payload_with_a_raw_secret_is_rejected_or_stored_without_it(world, secret, key, where):
    harness, tenant, redactor, _ = world
    redactor.add_known(secret)
    ref = {"backend": "aws-secretsmanager", "name": "dpe/unit-test", "scope": tenant}
    body = {"provider_id": "aws", "name": f"conn-{key}", "secret_ref": ref, "metadata": {}}
    if where == "top":
        body[key] = secret
    elif where == "secret_ref":
        body["secret_ref"] = {**ref, key: secret}
    else:  # metadata is free-form; only keys that name a secret can be recognised
        body["metadata"] = {(key if key != "value" else "secret_value"): secret}
    headers = harness.headers(tenant, Role.admin)
    created = harness.client.post("/v1/connections", json=body, headers=headers)
    assert created.status_code in (201, 422), created.text
    assert secret not in created.text
    listing = harness.client.get("/v1/connections", headers=headers)
    assert secret not in listing.text
    if created.status_code == 201:
        got = harness.client.get(f"/v1/connections/{created.json()['id']}", headers=headers)
        assert secret not in got.text
    assert secret not in _dump(harness.repo.for_tenant(harness.ctx(tenant)).audit.list())
    # Rejected payloads store nothing.
    if created.status_code == 422:
        assert all(c["name"] != f"conn-{key}" for c in listing.json())


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, key=st.sampled_from(SENSITIVE_KEYS), nest=st.booleans())
def test_blueprint_with_a_plaintext_secret_is_rejected_without_echo(world, secret, key, nest):
    harness, tenant, redactor, _ = world
    redactor.add_known(secret)
    _, project_id, env_id = _environment(harness, tenant)
    settings = {"rows": [{key: secret}]} if nest else {key: secret}
    body = {"project_id": project_id, "environment_id": env_id, "constraints": {},
            "components": [{"type": "kafka", "mode": "managed", "settings": settings}]}
    resp = harness.client.post("/v1/blueprints", json=body, headers=harness.headers(tenant, Role.builder))
    assert resp.status_code == 422 and secret not in resp.text
    validated = harness.client.post("/v1/blueprints/validate", json=body,
                                    headers=harness.headers(tenant, Role.builder))
    assert secret not in validated.text


# Feature: dpe-multitenant-platform, Property 11: Secrets never leave the system
@PROPERTY_SETTINGS
@given(secret=secret_values, fail=st.booleans())
def test_blueprint_and_run_bodies_never_hold_the_value(world, secret, fail):
    harness, tenant, redactor, runner = world
    redactor.add_known(secret)
    runner.secret, runner.fail = secret, fail
    tenant_repo, project_id, env_id = _environment(harness, tenant)
    client = harness.client
    ref = {"backend": "aws-secretsmanager", "name": "dpe/unit-test", "scope": tenant}
    body = {"project_id": project_id, "environment_id": env_id, "constraints": {"note": f"x {secret}"},
            "components": [{"type": "kafka", "mode": "managed", "name": f"n {secret}",
                            "settings": {"db_password": ref, "note": secret, "rows": [{"note": secret}]}}]}
    created = client.post("/v1/blueprints", json=body, headers=harness.headers(tenant, Role.builder))
    assert created.status_code == 201, created.text
    blueprint = created.json()
    assert secret not in created.text
    assert secret not in client.get(f"/v1/blueprints/{blueprint['id']}/versions",
                                    headers=harness.headers(tenant, Role.viewer)).text
    planned = client.post("/v1/deployments/plan", headers=harness.headers(tenant, Role.admin),
                          json={"blueprint_id": blueprint["id"], "blueprint_version": blueprint["version"]})
    assert planned.status_code == 202, planned.text
    run_id = planned.json()["id"]
    assert secret not in planned.text
    run = client.get(f"/v1/deployments/{run_id}", headers=harness.headers(tenant, Role.viewer))
    assert run.json()["status"] == ("failed" if fail else "succeeded")
    assert secret not in run.text
    assert secret not in client.get(f"/v1/deployments/{run_id}/logs", headers=harness.headers(tenant, Role.viewer)).text
    if not fail:
        approved = client.post(f"/v1/deployments/{run_id}/approve", json={"comment": f"ok {secret}"},
                               headers=harness.headers(tenant, Role.approver))
        assert approved.status_code == 200, approved.text
        assert secret not in approved.text
    assert secret not in _dump(tenant_repo.audit.list())
