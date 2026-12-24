"""Task 16.2: control plane OpenTelemetry. In-memory exporters; no secret-shaped value may reach any signal."""
from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from dpe.telemetry import (
    JsonLogFormatter, OtelLogHandler, ScrubbingFilter, Telemetry, bind_context, build_resource, configure_logging,
    set_telemetry,
)
from dpe_api.app import create_app
from dpe_store.models import RunAction, RunStatus
from dpe_worker import JobResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
from worker_world import ScriptedRunner, make_world, make_worker  # noqa: E402

SECRET = "password=hunter2-super-secret-value"
RAW = "hunter2-super-secret-value"
AKIA = "AKIAABCDEFGHIJKLMNOP"


@pytest.fixture
def signals():
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    reader = InMemoryMetricReader()
    tracer_provider = TracerProvider(resource=build_resource("dpe-test"))
    tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(logs))
    set_telemetry(Telemetry.from_providers(tracer_provider, MeterProvider(metric_readers=[reader]), logger_provider))
    handler = OtelLogHandler(logger_provider)
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield spans, logs, reader
    root.removeHandler(handler)
    set_telemetry(None)


def _everything(spans, logs, reader) -> str:
    out = [json.dumps(dict(s.attributes), default=str) + (s.status.description or "") + s.name
           for s in spans.get_finished_spans()]
    out += [str(r.log_record.body) + json.dumps(dict(r.log_record.attributes or {}), default=str)
            for r in logs.get_finished_logs()]
    data = reader.get_metrics_data()
    out.append(str(data))
    return "\n".join(out)


def test_secret_in_error_never_reaches_log_or_span(signals):
    spans, logs, reader = signals
    from dpe.telemetry import get_telemetry
    log = logging.getLogger("dpe.test")
    with bind_context(tenant_id="t1", run_id="r1"):
        with pytest.raises(RuntimeError):
            with get_telemetry().span("op", {"detail": SECRET, "key": AKIA}):
                try:
                    raise RuntimeError(f"upstream said {SECRET} and {AKIA}")
                except RuntimeError:
                    log.exception("failed with %s", SECRET, extra={"detail": SECRET})
                    raise
    text = _everything(spans, logs, reader)
    assert "op" in text and RAW not in text and AKIA not in text
    assert logs.get_finished_logs() and spans.get_finished_spans()


def test_json_log_has_tenant_run_and_trace_ids_and_no_secret(signals):
    from dpe.telemetry import get_telemetry
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(ScrubbingFilter())
    log = logging.getLogger("dpe.test.json")
    log.addHandler(handler)
    try:
        with bind_context(tenant_id="t1", run_id="r1"), get_telemetry().span("op"):
            try:
                raise ValueError(f"bad {SECRET}")
            except ValueError:
                log.error("boom %s", AKIA, exc_info=True)
    finally:
        log.removeHandler(handler)
    line = json.loads(stream.getvalue().strip())
    assert line["tenant_id"] == "t1" and line["run_id"] == "r1" and len(line["trace_id"]) == 32
    assert RAW not in stream.getvalue() and AKIA not in stream.getvalue()


def test_api_request_span_metric_and_tenant_without_query_or_body(signals):
    spans, logs, reader = signals
    client = TestClient(create_app())
    client.get("/health?token=" + AKIA)
    finished = [s for s in spans.get_finished_spans() if s.name.startswith("GET")]
    assert finished and finished[0].attributes["http.response.status_code"] == 200
    assert AKIA not in _everything(spans, logs, reader)
    names = {m.name for rm in reader.get_metrics_data().resource_metrics for sm in rm.scope_metrics
             for m in sm.metrics}
    assert {"dpe.http.server.requests", "dpe.http.server.duration"} <= names


def test_worker_job_span_and_metrics_carry_tenant_project_environment(signals):
    spans, logs, reader = signals
    world = make_world()
    worker, queue = make_worker(world, _Scripted([JobResult(True, outputs={"k": "v"})]))
    run = world.new_run(RunAction.plan)
    queue.enqueue(run.id, world.ctx)
    assert worker.run_once()
    job_span = next(s for s in spans.get_finished_spans() if s.name == "dpe.worker.job")
    assert job_span.attributes["dpe.tenant"] == world.ctx.tenant_id
    assert job_span.attributes["dpe.run_id"] == run.id and job_span.attributes["dpe.job.outcome"] == "succeeded"
    assert job_span.attributes["dpe.project"] and job_span.attributes["dpe.environment"]
    points = {m.name: m.data.data_points for rm in reader.get_metrics_data().resource_metrics
              for sm in rm.scope_metrics for m in sm.metrics}
    assert points["dpe.worker.jobs.claimed"][0].value == 1 and points["dpe.worker.jobs.succeeded"][0].value == 1
    assert points["dpe.worker.job.duration"][0].attributes["dpe.tenant"] == world.ctx.tenant_id
    assert world.t.runs.get(run.id).status == RunStatus.succeeded


def test_worker_secret_in_runner_error_never_reaches_signals(signals):
    spans, logs, reader = signals
    world = make_world()
    worker, queue = make_worker(world, _Raising())
    run = world.new_run(RunAction.plan)
    queue.enqueue(run.id, world.ctx)
    assert worker.run_once()
    assert RAW not in _everything(spans, logs, reader) and AKIA not in _everything(spans, logs, reader)


def test_disabled_without_endpoint_and_resource_attributes(monkeypatch):
    for name in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
                 "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    telemetry = Telemetry.from_env("dpe-api", {})
    assert telemetry.tracer_provider is None and telemetry.meter_provider is None
    assert telemetry.logger_provider is None
    monkeypatch.setenv("DPE_DEPLOYMENT_ENVIRONMENT", "staging")
    attrs = build_resource("dpe-api").attributes
    assert attrs["service.name"] == "dpe-api" and attrs["deployment.environment"] == "staging"
    assert attrs["service.version"] == (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
    enabled = Telemetry.from_env("dpe-api", {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"})
    assert enabled.tracer_provider and enabled.meter_provider and enabled.logger_provider
    enabled.tracer_provider.shutdown()


class _Scripted:
    def __init__(self, results):
        self.results = list(results)

    def run(self, job, ctx, secrets):
        return self.results.pop(0)


class _Raising:
    def run(self, job, ctx, secrets):
        raise RuntimeError(f"cloud error {SECRET} {AKIA}")


# ---- library loggers and tracebacks (pilot fixes) --------------------------------------------------------------
_LIBRARIES = ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy", "httpx", "boto3", "botocore")


@pytest.fixture
def configured(monkeypatch):
    """``configure_logging`` with an in-memory OTel log handler; global logging state is restored afterwards."""
    root = logging.getLogger()
    saved_root = (list(root.handlers), list(root.filters), root.level)
    saved_factory = logging.getLogRecordFactory()
    saved_libs = {n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate,
                      list(logging.getLogger(n).filters)) for n in _LIBRARIES}
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)  # the stream handler binds to sys.stderr when it is created
    private = logging.StreamHandler(io.StringIO())
    for name in ("uvicorn.access", "uvicorn.error"):  # what uvicorn's default LOGGING_CONFIG does
        logging.getLogger(name).addHandler(private)
        logging.getLogger(name).propagate = False
    logs = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(logs))
    configure_logging(handlers=[OtelLogHandler(provider)])
    yield logs, stderr, private
    root.handlers[:], root.filters[:] = saved_root[0], saved_root[1]
    root.setLevel(saved_root[2])
    logging.setLogRecordFactory(saved_factory)
    for name, (handlers, propagate, filters) in saved_libs.items():
        lib = logging.getLogger(name)
        lib.handlers[:], lib.propagate, lib.filters[:] = handlers, propagate, filters


def _exported(logs) -> str:
    return "\n".join(str(r.log_record.body) + json.dumps(dict(r.log_record.attributes or {}), default=str)
                     for r in logs.get_finished_logs())


def test_uvicorn_loggers_propagate_to_the_root_and_keep_no_private_handlers(configured):
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lib = logging.getLogger(name)
        assert lib.propagate is True and lib.handlers == []


def test_library_records_never_carry_a_secret_shaped_value_to_the_log_or_the_exporter(configured):
    logs, stderr, private = configured
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "10.0.0.1", "GET", f"/x?key={AKIA}", "1.1", 200)
    logging.getLogger("uvicorn.error").error("startup failed: %s", SECRET)
    logging.getLogger("sqlalchemy.engine.Engine").warning("SELECT %s", SECRET)
    logging.getLogger("httpx").info('HTTP Request: GET https://example.invalid/?token=%s "200 OK"', AKIA)
    logging.getLogger("botocore.credentials").info("Found credentials: %s", SECRET)
    err = stderr.getvalue()
    exported = _exported(logs)
    for text in (err, exported, private.stream.getvalue()):
        assert RAW not in text and AKIA not in text
    assert err.count("\n") >= 5 and len(logs.get_finished_logs()) >= 5
    assert "uvicorn.access" in err and "10.0.0.1" in err


def _failing_operation_with_a_secret():
    raise ValueError(f"upstream said {SECRET} and {AKIA}")


def test_traceback_is_kept_with_frames_and_scrubbed(configured):
    logs, stderr, _ = configured
    log = logging.getLogger("dpe.test.traceback")
    try:
        _failing_operation_with_a_secret()
    except ValueError:
        log.exception("operation failed")
    err = stderr.getvalue()
    line = json.loads(err.strip().splitlines()[-1])
    exported = _exported(logs)
    assert "Traceback" in line["exception"] and "_failing_operation_with_a_secret" in line["exception"]
    assert "_failing_operation_with_a_secret" in exported and "ValueError" in exported
    for text in (err, exported):
        assert RAW not in text and AKIA not in text


def test_a_handler_added_later_still_receives_scrubbed_records(configured):
    stream = io.StringIO()
    late = logging.StreamHandler(stream)  # no filter, no formatter of ours
    root = logging.getLogger()
    root.addHandler(late)
    try:
        logging.getLogger("dpe.test.late").warning("value %s", SECRET)
        logging.getLogger("httpx").warning("value %s", AKIA)
    finally:
        root.removeHandler(late)
    assert RAW not in stream.getvalue() and AKIA not in stream.getvalue() and "value" in stream.getvalue()


# ---- OTel review gaps ------------------------------------------------------------------------------------------
def _points(reader) -> dict:
    return {m.name: m.data.data_points for rm in reader.get_metrics_data().resource_metrics
            for sm in rm.scope_metrics for m in sm.metrics}


def _api_world():
    import importlib.util
    spec = importlib.util.spec_from_file_location("api_world_obs", Path(__file__).parents[1] / "api" / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.World()


def test_authenticated_api_span_carries_the_credentials_tenant(signals):
    spans, logs, reader = signals
    world = _api_world()
    response = world.client.get("/v1/projects", headers=world.headers("a"))
    assert response.status_code == 200
    finished = [s for s in spans.get_finished_spans() if s.name.startswith("GET /v1/projects")]
    assert finished and finished[0].attributes["dpe.tenant"] == world.tenant_ids["a"]
    assert all(s.attributes.get("dpe.tenant") != world.tenant_ids["b"] for s in spans.get_finished_spans())


def _job_counter(reader, name: str) -> int:
    return sum(p.value for p in _points(reader).get(f"dpe.worker.jobs.{name}", []))


@pytest.mark.parametrize("result, action, expected", [
    (JobResult(False, "terraform_failed", False), RunAction.plan, "failed"),
    (JobResult(False, "terraform_failed", True), RunAction.plan, "retried"),
    (JobResult(False, "terraform_failed", True, change_started=True), RunAction.apply, "needs_review"),
    (JobResult(False, cancelled=True), RunAction.plan, "cancelled"),
])
def test_worker_outcome_counters(signals, result, action, expected):
    spans, logs, reader = signals
    world = make_world()
    worker, queue = make_worker(world, ScriptedRunner([result]))
    run = world.new_run(action)
    queue.enqueue(run.id, world.ctx, max_attempts=3)
    assert worker.run_once()
    assert _job_counter(reader, expected) == 1 and _job_counter(reader, "claimed") == 1
    job_span = next(s for s in spans.get_finished_spans() if s.name == "dpe.worker.job")
    assert job_span.attributes["dpe.job.outcome"] == expected


def test_scheduled_worker_initialises_telemetry_and_a_failing_tick_is_counted_without_stopping(monkeypatch):
    import dpe_store.postgres
    import dpe_worker.scheduled_main as scheduled_main
    from dpe_store import InMemoryRepository
    names: list[str] = []
    monkeypatch.setenv("DPE_DATABASE_URL", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setattr(dpe_store.postgres, "PostgresRepository", lambda url: InMemoryRepository())
    monkeypatch.setattr(scheduled_main, "init_telemetry", lambda name, *a, **k: names.append(name))
    monkeypatch.setattr(scheduled_main, "run_forever", lambda *a, **k: None)
    monkeypatch.setattr(scheduled_main.signal, "signal", lambda *a, **k: None)
    scheduled_main.main()
    assert names == ["dpe-scheduled-worker"]

    class Boom:
        def maybe_tick(self):
            raise RuntimeError(SECRET)

    world = make_world()
    worker, queue = make_worker(world, ScriptedRunner([JobResult(True)]), scheduled=Boom())
    worker._tick_scheduled()
    worker._tick_scheduled()
    assert worker.scheduled_failures == 2


def test_otlp_enabled_path_builds_three_providers_and_exports_scrubbed_logs():
    telemetry = Telemetry.from_env("dpe-api", {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:1"})
    assert telemetry.tracer_provider and telemetry.meter_provider and telemetry.logger_provider
    logs = InMemoryLogRecordExporter()
    telemetry.logger_provider.add_log_record_processor(SimpleLogRecordProcessor(logs))
    log = logging.getLogger("dpe.test.otlp")
    handler = OtelLogHandler(telemetry.logger_provider)
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        log.info("sending %s", SECRET, extra={"detail": AKIA})
    finally:
        log.removeHandler(handler)
        telemetry.shutdown()
    exported = _exported(logs)
    assert "sending" in exported and RAW not in exported and AKIA not in exported
