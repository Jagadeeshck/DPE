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
    JsonLogFormatter, OtelLogHandler, ScrubbingFilter, Telemetry, bind_context, build_resource, set_telemetry,
)
from dpe_api.app import create_app
from dpe_store.models import RunAction, RunStatus
from dpe_worker import JobResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
from worker_world import make_world, make_worker  # noqa: E402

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
