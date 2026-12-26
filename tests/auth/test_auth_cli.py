from __future__ import annotations
from datetime import timedelta

import os
import stat

import pytest
from auth_world import aw, mem  # noqa: F401

from dpe_api import auth_cli
from dpe_api.app import create_app
from dpe_api.auth_realms import passwords


def _password_from(out: str) -> str:
    path = out.split(" written to ", 1)[1].split("\n")[0].strip()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    with open(path, encoding="utf-8") as handle:
        return handle.read().strip()


def test_reset_password_sets_a_one_time_password_clears_the_lock_and_audits(mem, capsys, tmp_path):  # noqa: F811
    mem.new_tenant("ta")
    user, old = mem.make_user("ta", role="viewer")
    body = mem.login("ta", user.username, old).json()
    mem.tctx("ta").local_users.lock(user.id, mem.clock() + timedelta(days=1))
    assert mem.tctx("ta").local_users.get(user.id).locked_until is not None
    code = auth_cli.main(["reset-password", user.username, "--tenant", mem.slugs["ta"], "--output-dir", str(tmp_path)],
                         repo_factory=lambda: mem.repo)
    out = capsys.readouterr().out
    assert code == 0 and "New one-time password" in out
    new_password = _password_from(out)
    assert new_password not in out  # only the path is printed
    stored = mem.tctx("ta").local_users.get(user.id)
    assert stored.must_change_password and stored.locked_until is None and stored.failed_attempts == 0
    assert passwords.verify_password(stored.password_hash, new_password) and not passwords.verify_password(
        stored.password_hash, old)
    assert mem.client.get("/v1/me", headers=mem.bearer(body)).status_code == 401  # sessions revoked
    events = [e for e in mem.tctx("ta").audit.list() if e.action == "auth.password_reset"]
    assert len(events) == 1 and events[0].actor_id == "host-cli" and events[0].actor_type.value == "system"
    assert new_password not in events[0].model_dump_json()
    assert mem.login("ta", user.username, new_password).json() == {"step": "password_change_required"}


def test_unknown_and_ambiguous_users_fail_with_the_same_generic_message(mem, capsys, monkeypatch,
                                                                        tmp_path):  # noqa: F811
    monkeypatch.setenv("DPE_BOOTSTRAP_DIR", str(tmp_path))
    mem.new_tenant("ta")
    mem.new_tenant("tb")
    mem.make_user("ta", "twin", role=None)
    mem.make_user("tb", "twin", role=None)
    unknown = auth_cli.main(["reset-password", "nobody-here"], repo_factory=lambda: mem.repo)
    first = capsys.readouterr().err
    ambiguous = auth_cli.main(["reset-password", "twin"], repo_factory=lambda: mem.repo)
    second = capsys.readouterr().err
    assert unknown == ambiguous == 1 and first == second == auth_cli.NOT_RESET + "\n"
    assert auth_cli.main(["reset-password", "twin", "--tenant", mem.slugs["tb"]], repo_factory=lambda: mem.repo) == 0


def test_the_command_needs_a_database_url(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DPE_DATABASE_URL", raising=False)
    monkeypatch.setenv("DPE_BOOTSTRAP_DIR", str(tmp_path))
    assert auth_cli.main(["reset-password", "someone"]) == 1
    assert "DPE_DATABASE_URL" in capsys.readouterr().err


def test_reset_with_a_database(aw, monkeypatch, capsys, tmp_path):  # noqa: F811
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not url or type(aw.repo).__name__ != "PostgresRepository":
        pytest.skip("needs the PostgreSQL variant")
    aw.new_tenant("ta")
    user, old = aw.make_user("ta")
    monkeypatch.setenv("DPE_DATABASE_URL", url)
    assert auth_cli.main(["reset-password", user.username, "--tenant", aw.slugs["ta"],
                          "--output-dir", str(tmp_path)]) == 0
    new_password = _password_from(capsys.readouterr().out)
    fresh = aw.tctx("ta").local_users.get(user.id)
    assert passwords.verify_password(fresh.password_hash, new_password) and fresh.must_change_password
    assert any(e.action == "auth.password_reset" and e.actor_id == "host-cli" for e in aw.tctx("ta").audit.list())


def test_no_http_route_performs_a_reset_without_authentication(mem):  # noqa: F811
    mem.new_tenant("ta")
    user, _ = mem.make_user("ta")
    assert [path for path in create_app().openapi()["paths"] if "reset" in path] == []
    for method, path in (("put", f"/v1/auth/users/{user.id}"), ("post", "/v1/auth/password/change"),
                         ("post", f"/v1/auth/users/{user.id}/unlock")):
        resp = mem.client.request(method, path, json={"reset_password": True, "current_password": "x", "new_password": "y"})
        assert resp.status_code == 401
    # the admin route needs the admin role as well
    assert mem.client.put(f"/v1/auth/users/{user.id}", json={"reset_password": True},
                          headers=mem.headers("a", "viewer")).status_code == 403


def test_reset_password_needs_an_output_directory(mem, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv("DPE_BOOTSTRAP_DIR", raising=False)
    mem.new_tenant("ta")
    user, _ = mem.make_user("ta")
    assert auth_cli.main(["reset-password", user.username], repo_factory=lambda: mem.repo) == 1
    assert "--output-dir" in capsys.readouterr().err
    assert not mem.tctx("ta").local_users.get(user.id).must_change_password


def test_reset_mfa_removes_totp_and_recovery_codes_and_audits(mem, capsys):  # noqa: F811
    mem.new_tenant("ta", {"mfa_policy": {"required_roles": ["admin"]}})
    user, password = mem.make_user("ta", role="admin")
    body = mem.full_login("ta", user.username, password)
    assert mem.tctx("ta").local_users.get(user.id).mfa.totp_enrolled
    assert auth_cli.main(["reset-mfa", user.username, "--tenant", mem.slugs["ta"]], repo_factory=lambda: mem.repo) == 0
    stored = mem.tctx("ta").local_users.get(user.id)
    assert not stored.mfa.totp_enrolled and stored.mfa.totp_ref is None and stored.mfa.recovery_hashes == []
    assert mem.client.get("/v1/me", headers=mem.bearer(body)).status_code == 401
    events = [e for e in mem.tctx("ta").audit.list() if e.action == "auth.mfa_reset"]
    assert len(events) == 1 and events[0].actor_id == "host-cli"
    assert mem.login("ta", user.username, password).json()["step"] == "mfa_enrol"


def test_retire_key_refuses_the_active_key_and_retires_a_rotated_one(mem, capsys):  # noqa: F811
    mem.services.signer.ensure()
    active = next(k for k in mem.repo.platform.signing_keys.list() if k.status == "active")
    assert auth_cli.main(["retire-key", "--", active.kid], repo_factory=lambda: mem.repo) == 1
    assert auth_cli.main(["retire-key", "--", "no-such-kid"], repo_factory=lambda: mem.repo) == 1
    from dpe_api.auth_realms.tokens import generate_rsa_pem
    from dpe_store.models import SecretRef
    new_ref = SecretRef(backend="env", name="DPE_TEST_SIGNING_KEY_2", scope="platform")
    mem.backend.values[new_ref.name] = generate_rsa_pem()
    mem.clock.advance(1)
    mem.services.signer.rotate(new_ref)
    assert active.kid in [k["kid"] for k in mem.services.signer.jwks()["keys"]]  # overlapping
    assert auth_cli.main(["retire-key", "--", active.kid], repo_factory=lambda: mem.repo) == 0
    assert active.kid not in [k["kid"] for k in mem.services.signer.jwks()["keys"]]
