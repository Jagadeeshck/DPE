"""Container entry points for the worker images.

``python dpe_entry.py worker``     job worker (Terraform jobs from the PostgreSQL queue)
``python dpe_entry.py scheduled``  scheduled worker (access grants, revokes, sweeps, incident clearance)
``python dpe_entry.py alive``      exit 0 when the heartbeat file is fresh (used by probes and healthchecks)

Both long-running modes touch a heartbeat file so a probe can tell a stuck process from a running one. Settings come
from the environment only; no secret value is read here.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

HEARTBEAT = Path(os.environ.get("DPE_HEARTBEAT_FILE", "/tmp/dpe-alive"))
HEARTBEAT_EVERY = 10.0
MAX_AGE = 60.0


def _beat(stop: threading.Event) -> None:
    while not stop.is_set():
        HEARTBEAT.touch()
        stop.wait(HEARTBEAT_EVERY)


def _start(stop: threading.Event) -> None:
    HEARTBEAT.touch()
    threading.Thread(target=_beat, args=(stop,), daemon=True).start()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())


def _database_url() -> str:
    url = os.environ.get("DPE_DATABASE_URL")
    if not url:
        raise SystemExit("DPE_DATABASE_URL is required")
    return url


def run_worker() -> None:
    from dpe.secrets import SecretResolver
    from dpe_providers import default_registry
    from dpe_state import ModePolicy
    from dpe_store.postgres import PostgresRepository
    from dpe_worker.credentials import JsonEnvCredentialIssuer
    from dpe_worker.preflight import PreflightFailure
    from dpe_worker.process import SubprocessExecutor
    from dpe_worker.queue_pg import PostgresJobQueue
    from dpe_worker.scheduled_main import build_scheduled_tasks
    from dpe_worker.terraform_runner import TerraformJobRunner
    from dpe_worker.worker import Worker

    logging.basicConfig(level=logging.INFO)
    dev_mode = os.environ.get("DPE_DEV_MODE", "false").lower() == "true"
    repository = PostgresRepository(_database_url())
    queue = PostgresJobQueue(repository)
    resolver = SecretResolver({}, dev_mode=dev_mode)

    def backend_factory(record, account):  # noqa: ANN001 - signature fixed by BackendFactory
        # No storage or Terraform Cloud client ships in this build. Jobs fail with a clear, non-retryable reason.
        raise PreflightFailure("state_backend_unavailable", False,
                               "no state backend client is configured in this worker build")

    runner = TerraformJobRunner(repository, default_registry(), SubprocessExecutor(), JsonEnvCredentialIssuer(),
                                backend_factory, ModePolicy(dev_mode=dev_mode), queue,
                                os.environ.get("DPE_WORK_ROOT", "/work"),
                                terraform_bin=os.environ.get("DPE_TERRAFORM_BIN", "terraform"),
                                terraform_root=os.environ.get("DPE_TERRAFORM_ROOT", "/app"))
    stop = threading.Event()
    _start(stop)
    scheduled = build_scheduled_tasks(repository, resolver) if os.environ.get("DPE_WORKER_RUN_SCHEDULED") == "true" \
        else None
    Worker(queue, repository, runner, secrets=resolver, scheduled=scheduled).run_forever(stop)


def run_scheduled() -> None:
    from dpe_worker import scheduled_main

    stop = threading.Event()
    _start(stop)
    scheduled_main.main()


def alive() -> int:
    try:
        return 0 if time.time() - HEARTBEAT.stat().st_mtime < MAX_AGE else 1
    except OSError:
        return 1


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "worker":
        run_worker()
    elif mode == "scheduled":
        run_scheduled()
    elif mode == "alive":
        return alive()
    else:
        print("usage: dpe_entry.py worker|scheduled|alive", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
