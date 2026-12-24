"""Liveness and readiness endpoints for orchestrators. Unauthenticated, no tenant data.

``/healthz`` has no dependencies. ``/readyz`` needs a reachable database whose migrations are at head. Failure
bodies carry check names and fixed states only, never connection strings or driver messages.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text

from dpe.db_settings import DatabaseSettingsError, resolve_database_url
from dpe_store.postgres import normalize_url

router = APIRouter(tags=["health"])

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
_engines: dict[str, Any] = {}


def migration_heads() -> set[str]:
    """Head revision ids from the migration scripts shipped with this build."""
    cfg = Config(str(_MIGRATIONS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    return set(ScriptDirectory.from_config(cfg).get_heads())


def check_database() -> dict[str, str]:
    """Return ``{"database": state, "migrations": state}`` where state is ``ok`` or a fixed failure word."""
    try:
        url = resolve_database_url()
    except DatabaseSettingsError:
        return {"database": "unreachable", "migrations": "unknown"}
    if not url:
        return {"database": "not_configured", "migrations": "unknown"}
    try:
        engine = _engines.get(url)
        if engine is None:
            engine = create_engine(normalize_url(url), pool_pre_ping=True, pool_size=1, max_overflow=0,
                                   connect_args={"timeout": 3})
            _engines[url] = engine
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            try:
                current = {row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))}
            except Exception:  # noqa: BLE001 - a missing table means migrations never ran
                return {"database": "ok", "migrations": "not_applied"}
    except Exception:  # noqa: BLE001 - never leak driver messages
        return {"database": "unreachable", "migrations": "unknown"}
    return {"database": "ok", "migrations": "ok" if current == migration_heads() else "not_at_head"}


# Replaceable in tests.
checker: Callable[[], dict[str, str]] = check_database


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> JSONResponse:
    checks = checker()
    ready = all(state == "ok" for state in checks.values())
    return JSONResponse(status_code=200 if ready else 503,
                        content={"status": "ready" if ready else "not_ready", "checks": checks})
