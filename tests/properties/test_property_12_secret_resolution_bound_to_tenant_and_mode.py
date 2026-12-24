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
# --- platform-file backend (the Kibana signal token) ---------------------------------------------------------------
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from dpe.secrets import PLATFORM_FILE_BACKEND, TENANT_NAME_PREFIXES, PlatformFileSecretBackend  # noqa: E402
from dpe_obs.signal_token import PlatformSecretRef  # noqa: E402
file_tenants = st.from_regex(r"[a-z0-9][a-z0-9-]{3,20}", fullmatch=True)
def _write(root: Path, tenant: str, value: str, mode: int = 0o400) -> None:
    target = root / "tenants" / tenant / "kibana-signal-token"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value + "\n")
    target.chmod(mode)
def _platform_resolver(root: Path, dev_mode: bool) -> SecretResolver:
    return SecretResolver({PLATFORM_FILE_BACKEND: PlatformFileSecretBackend(str(root))}, dev_mode=dev_mode,
                          name_prefixes=TENANT_NAME_PREFIXES)
# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@PROPERTY_SETTINGS
@given(pair=tenant_pairs, secret=secret_values, dev_mode=st.booleans())
def test_platform_file_reference_is_bound_to_its_tenant(pair, secret, dev_mode):
    owner, other = pair
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        _write(root, owner, secret)
        _write(root, other, "unit-test-other")
        resolver = _platform_resolver(root, dev_mode)
        ref = PlatformSecretRef(PLATFORM_FILE_BACKEND, f"dpe/tenants/{owner}/kibana-signal-token", owner)
        assert resolver.resolve(ref, owner).reveal() == secret
        with pytest.raises(SecretScopeError) as refused:
            resolver.resolve(ref, other)
        _no_value(refused.value, secret)
        # A name under another tenant's namespace is refused even when the scope matches the caller.
        cross = PlatformSecretRef(PLATFORM_FILE_BACKEND, f"dpe/tenants/{other}/kibana-signal-token", owner)
        with pytest.raises(SecretScopeError):
            resolver.resolve(cross, owner)
# Feature: dpe-multitenant-platform, Property 12: Secret resolution is bound to tenant and mode
@PROPERTY_SETTINGS
@given(tenant=tenants, secret=secret_values,
       mode=st.sampled_from([0o440, 0o444, 0o640, 0o644, 0o604, 0o660, 0o777]))
def test_platform_file_refuses_group_or_world_access_without_leaking(tenant, secret, mode):
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        _write(root, tenant, secret, mode)
        ref = PlatformSecretRef(PLATFORM_FILE_BACKEND, f"dpe/tenants/{tenant}/kibana-signal-token", tenant)
        with pytest.raises(SecretBackendUnavailable) as refused:
            _platform_resolver(root, False).resolve(ref, tenant)
        _no_value(refused.value, secret)
def test_platform_file_path_rules(tmp_path):
    root = tmp_path / "root"
    _write(root, "acme", "unit-test-token-1")
    outside = tmp_path / "outside"
    outside.write_text("unit-test-outside\n")
    outside.chmod(0o400)
    (root / "tenants" / "acme" / "link").symlink_to(outside)
    (root / "tenants" / "acme" / "inner").symlink_to(root / "tenants" / "acme" / "kibana-signal-token")
    big = root / "tenants" / "acme" / "big"
    big.write_text("x" * 5000)
    big.chmod(0o400)
    (root / "tenants" / "acme" / "adir").mkdir()
    resolver = _platform_resolver(root, False)
    def ref(name: str) -> PlatformSecretRef:
        return PlatformSecretRef(PLATFORM_FILE_BACKEND, f"dpe/tenants/acme/{name}", "acme")
    assert resolver.resolve(ref("kibana-signal-token"), "acme").reveal() == "unit-test-token-1"
    assert resolver.resolve(ref("inner"), "acme").reveal() == "unit-test-token-1"  # symlink that stays inside the root
    for bad in ("link", "../acme/kibana-signal-token", "a/../kibana-signal-token", "/etc/passwd", "kibana\x00x",
                "adir", "missing", "big", ""):
        with pytest.raises((SecretScopeError, SecretBackendUnavailable)):
            resolver.resolve(ref(bad), "acme")
    unset = SecretResolver({PLATFORM_FILE_BACKEND: PlatformFileSecretBackend(None)}, name_prefixes=TENANT_NAME_PREFIXES)
    with pytest.raises(SecretBackendUnavailable):
        unset.resolve(ref("kibana-signal-token"), "acme")
def test_platform_file_flat_layout_and_trailing_newlines(tmp_path):
    (tmp_path / "tenants.acme.kibana-signal-token").write_text("unit-test-flat\n\n")
    (tmp_path / "tenants.acme.kibana-signal-token").chmod(0o400)
    resolver = SecretResolver({PLATFORM_FILE_BACKEND: PlatformFileSecretBackend(str(tmp_path), "flat")},
                              name_prefixes=TENANT_NAME_PREFIXES)
    ref = PlatformSecretRef(PLATFORM_FILE_BACKEND, "dpe/tenants/acme/kibana-signal-token", "acme")
    assert resolver.resolve(ref, "acme").reveal() == "unit-test-flat"
    with pytest.raises(SecretBackendUnavailable):  # flat layout holds no sub-paths
        resolver.resolve(PlatformSecretRef(PLATFORM_FILE_BACKEND, "dpe/tenants/acme/a/b", "acme"), "acme")
