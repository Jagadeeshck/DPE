from __future__ import annotations
import pytest
from dpe.db_settings import DatabaseSettingsError, database_configured, resolve_database_url
from dpe_worker.settings import SettingsError, WorkerSettings

PW = "p@ss:w/rd#1"


def test_url_only_is_returned_unchanged():
    url = "postgresql://dpe:plain@db.internal:5432/dpe"
    assert resolve_database_url({"DPE_DATABASE_URL": url}) == url


def test_unset_url_is_none():
    assert resolve_database_url({}) is None
    assert not database_configured({})


def test_password_file_only_builds_url_in_memory(tmp_path):
    f = tmp_path / "pw"
    f.write_text(PW + "\n")
    env = {"DPE_DATABASE_URL": "postgresql://dpe@db.internal:5433/dpe?sslmode=require",
           "DPE_DATABASE_PASSWORD_FILE": str(f)}
    url = resolve_database_url(env)
    assert url == "postgresql://dpe:p%40ss%3Aw%2Frd%231@db.internal:5433/dpe?sslmode=require"
    assert "DPE_DATABASE_PASSWORD" not in env["DPE_DATABASE_URL"]


def test_url_with_password_and_file_is_an_error(tmp_path):
    f = tmp_path / "pw"
    f.write_text(PW)
    env = {"DPE_DATABASE_URL": "postgresql://dpe:inline-secret@db/dpe", "DPE_DATABASE_PASSWORD_FILE": str(f)}
    with pytest.raises(DatabaseSettingsError) as err:
        resolve_database_url(env)
    assert "inline-secret" not in str(err.value) and PW not in str(err.value)


def test_missing_file_is_an_error_without_secret(tmp_path):
    env = {"DPE_DATABASE_URL": "postgresql://dpe@db/dpe", "DPE_DATABASE_PASSWORD_FILE": str(tmp_path / "absent")}
    with pytest.raises(DatabaseSettingsError) as err:
        resolve_database_url(env)
    assert str(tmp_path) not in str(err.value)


def test_empty_file_is_an_error(tmp_path):
    f = tmp_path / "pw"
    f.write_text("\n")
    with pytest.raises(DatabaseSettingsError):
        resolve_database_url({"DPE_DATABASE_URL": "postgresql://dpe@db/dpe", "DPE_DATABASE_PASSWORD_FILE": str(f)})


def test_worker_settings_use_the_password_file(tmp_path):
    f = tmp_path / "pw"
    f.write_text("s3cret")
    settings = WorkerSettings.from_env({"DPE_DATABASE_URL": "postgresql://dpe@db/dpe",
                                        "DPE_DATABASE_PASSWORD_FILE": str(f)})
    assert settings.database_url == "postgresql://dpe:s3cret@db/dpe"
    with pytest.raises(SettingsError) as err:
        WorkerSettings.from_env({"DPE_DATABASE_URL": "postgresql://dpe@db/dpe",
                                 "DPE_DATABASE_PASSWORD_FILE": str(tmp_path / "nope")})
    assert "s3cret" not in str(err.value)
