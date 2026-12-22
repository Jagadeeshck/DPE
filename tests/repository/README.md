# Repository tests

The suite in this directory runs against `InMemoryRepository` and, when a database is available, against
`PostgresRepository`. Postgres tests skip when `DPE_TEST_DATABASE_URL` is not set.

Start a disposable PostgreSQL (the `postgres` service in `docker-compose.yml` works too) and point the tests at it.
The URL must belong to a role that may create roles and databases (the default `postgres` superuser of the image):

```sh
docker run -d --rm --name dpe-pg-test -e POSTGRES_PASSWORD=<choose-a-password> -p 55432:5432 postgres:16-alpine
export DPE_TEST_DATABASE_URL='postgresql://postgres:<choose-a-password>@localhost:55432/postgres'
PYTHONPATH=src pytest tests/repository
```

The fixtures run `alembic upgrade head` (via `dpe_store.migrate`) first. To apply migrations by hand:
`DPE_DATABASE_URL=... alembic -c migrations/alembic.ini upgrade head`.
