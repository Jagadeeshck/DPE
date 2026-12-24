"""Alembic environment. Migrations are forward-only in production; ``downgrade`` exists for local and test use only."""
from __future__ import annotations


from alembic import context
from sqlalchemy import create_engine, pool

from dpe.db_settings import resolve_database_url
from dpe_store.postgres import normalize_url

config = context.config


def _url() -> str:
    url = context.get_x_argument(as_dictionary=True).get("url") or config.get_main_option("sqlalchemy.url")
    url = url or resolve_database_url()
    if not url:
        raise RuntimeError("no database URL: pass -x url=..., set DPE_DATABASE_URL (optionally with DPE_DATABASE_PASSWORD_FILE) or sqlalchemy.url")
    return normalize_url(url)


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
