"""Secret resolution is bound to tenant and mode (task 4.4)."""
from __future__ import annotations

import os
from contextlib import contextmanager

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import PROPERTY_SETTINGS, secret_values
from dpe.secrets import SecretBackendUnavailable, SecretResolver, SecretScopeError
from dpe.tenancy import Role, TenantContext
from dpe_api.dependencies import redactor as process_redactor
from dpe_api.routes_connections import DefaultConnectionVerifier
from dpe_store.models import Connection, SecretRef

CLOUD_BACKENDS = ["aws-secretsmanager", "gcp-secretmanager", "azure-keyvault"]
ALL_BACKENDS = CLOUD_BACKENDS + ["env"]
tenants = st.from_regex(r"[a-z0-9][a-z0-9-]{3,20}", fullmatch=True)
tenant_pairs = st.tuples(tenants, tenants).filter(lambda pair: pair[0] != pair[1])
env_names = st.from_regex(r"DPE_UNIT_TEST_[A-Z0-9]{4,10}", fullmatch=True)
ref_names = st.from_regex(r"dpe/[a-z0-9/_-]{1,30}", fullmatch=True)


class Holder:
    def __init__(self, value: str) -> None:
        self.value = value

    def fetch(self, name: str) -> str:
        return self.value


@contextmanager
def env_var(name: str, value: str | None):
    previous = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def _no_value(err: BaseException, secret: str) -> None:
    assert secret not in str(err) and secret not in repr(err)


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@PROPERTY_SETTINGS
@given(pair=tenant_pairs, name=ref_names, secret=secret_values, backend=st.sampled_from(ALL_BACKENDS),
       dev_mode=st.booleans(), var=env_names)
def test_reference_scoped_to_one_tenant_is_refused_for_another(pair, name, secret, backend, dev_mode, var):
    owner, other = pair
    with env_var(var, secret):
        ref = SecretRef(backend=backend, name=var if backend == "env" else name, scope=owner)
        resolver = SecretResolver({b: Holder(secret) for b in CLOUD_BACKENDS}, dev_mode=dev_mode)
        with pytest.raises(SecretScopeError) as refused:
            resolver.resolve(ref, other)
        _no_value(refused.value, secret)
        with pytest.raises(SecretScopeError):
            resolver.check(ref, other)
        # The owner is served when the backend is available in this mode.
        if backend != "env" or dev_mode:
            assert resolver.resolve(ref, owner).reveal() == secret


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@PROPERTY_SETTINGS
@given(pair=tenant_pairs, secret=secret_values, var=env_names, backends=st.sets(st.sampled_from(CLOUD_BACKENDS)))
def test_env_reference_resolves_only_in_dev_mode_and_only_for_the_owner(pair, secret, var, backends):
    owner, other = pair
    ref = SecretRef(backend="env", name=var, scope=owner)
    configured = {b: Holder("unit-test-unrelated") for b in backends}
    with env_var(var, secret):
        production = SecretResolver(configured, dev_mode=False)
        with pytest.raises(SecretBackendUnavailable) as refused:
            production.resolve(ref, owner)
        _no_value(refused.value, secret)
        # An env backend passed in explicitly does not enable the mode either.
        explicit = SecretResolver({**configured, "env": Holder(secret)}, dev_mode=False)
        with pytest.raises(SecretBackendUnavailable) as still_refused:
            explicit.resolve(ref, owner)
        _no_value(still_refused.value, secret)
        development = SecretResolver(configured, dev_mode=True)
        assert development.resolve(ref, owner).reveal() == secret
        with pytest.raises(SecretScopeError):
            development.resolve(ref, other)
    # In dev mode a variable that is not set is unavailable, not an empty value.
    with env_var(var, None):
        with pytest.raises(SecretBackendUnavailable):
            SecretResolver(configured, dev_mode=True).resolve(ref, owner)


# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@PROPERTY_SETTINGS
@given(pair=tenant_pairs, secret=secret_values, var=env_names, backend=st.sampled_from(ALL_BACKENDS),
       dev_mode=st.booleans())
def test_connection_verification_follows_the_same_rules(pair, secret, var, backend, dev_mode):
    owner, other = pair
    ref = SecretRef(backend=backend, name=var if backend == "env" else "dpe/unit-test", scope=owner)
    conn = Connection(id="c1", tenant_id=owner, created_at="2030-01-01T00:00:00Z", provider_id="aws",
                      name="unit-test", secret_ref=ref)
    resolver = SecretResolver({b: Holder(secret) for b in CLOUD_BACKENDS}, dev_mode=dev_mode)
    verifier = DefaultConnectionVerifier(resolver)
    ctx_owner = TenantContext(tenant_id=owner, user_id="unit-test-user", role=Role.admin)
    ctx_other = TenantContext(tenant_id=other, user_id="unit-test-user", role=Role.admin)
    with env_var(var, secret):
        assert verifier.verify_connection(conn, ctx_other) is False
        assert verifier.verify_connection(conn, ctx_owner) is (backend != "env" or dev_mode)
    # The resolved value is not kept on any process-wide state, so it cannot affect another tenant's output.
    assert process_redactor.redact_text(f"text {secret} text") == f"text {secret} text"
