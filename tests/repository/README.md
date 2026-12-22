# Repository tests

The suite in this directory runs against `InMemoryRepository` and, when a database is available, against
`PostgresRepository`. Postgres tests skip when `DPE_TEST_DATABASE_URL` is not set.

Start a disposable PostgreSQL (the `postgres` service in `docker-compose.yml` works too) and point the tests at it.
The URL must belong to a role that may create roles and databases (the default `postgres` superuser of the image):

```sh
docker run -d --rm --name dpe-pg-test -e POSTGRES_PASSWORD=<choose-a-password> -p 127.0.0.1:55432:5432 postgres:16-alpine
export DPE_TEST_DATABASE_URL='postgresql://postgres:<choose-a-password>@localhost:55432/postgres'
PYTHONPATH=src pytest tests/repository
```

The fixtures run `alembic upgrade head` (via `dpe_store.migrate`) first. To apply migrations by hand:
`DPE_DATABASE_URL=... alembic -c migrations/alembic.ini upgrade head`.
The driver is pg8000. A plain `postgresql://` URL is rewritten to `postgresql+pg8000://`. libpq-only options such as
`sslmode` are not supported, use `ssl_context` through SQLAlchemy `connect_args` instead.
`dpe_store.migrate.downgrade` is for these tests and local use only. Never run it against a database that holds audit data.
