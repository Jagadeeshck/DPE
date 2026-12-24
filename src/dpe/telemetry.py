"""OpenTelemetry setup for the API, worker and scheduled worker: traces, metrics and structured JSON logs.

* Export is OTLP/HTTP to the endpoint named by the standard ``OTEL_EXPORTER_OTLP_*`` variables. When none is set
  (or ``OTEL_SDK_DISABLED=true``) no exporter is created and the instruments are no-ops.
* Every log message, exception text and string span attribute passes through the shape scrubber
  (``dpe.secrets.shape_scrubber``), so a secret-shaped value never reaches a log line, a span or an exporter.
* Every log line carries ``tenant_id`` (when known), ``request_id`` or ``run_id``, and ``trace_id``.
* Telemetry never breaks the caller: failures are logged by exception type only.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterator, Mapping

from opentelemetry import metrics, trace
from opentelemetry.logs import LogRecord, SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import SpanKind, Status, StatusCode

from dpe import __version__
from dpe.secrets import shape_scrubber

logger = logging.getLogger(__name__)

_SCRUBBER = shape_scrubber()
_ENDPOINT_VARS = {
    "traces": ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
    "metrics": ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"),
    "logs": ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"),
}

# ---- scrubbing and context ------------------------------------------------------------------------------------


def scrub_text(text: object) -> str:
    return _SCRUBBER.scrub_text(str(text))


def safe_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    """Attributes with every string value scrubbed and every non-primitive value dropped."""
    safe: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        if value is None:
            continue
        if isinstance(value, str):
            safe[key] = scrub_text(value)
        elif isinstance(value, (bool, int, float)):
            safe[key] = value
    return safe


_context: contextvars.ContextVar[dict[str, str | None] | None] = contextvars.ContextVar("dpe_log_context", default=None)


@contextlib.contextmanager
def bind_context(**fields: str | None) -> Iterator[dict[str, str | None]]:
    """Bind log fields (``tenant_id``, ``request_id``, ``run_id``) for the current context. The returned dict is
    shared by reference, so code running in a copied context (a threadpool dependency) can still fill it in."""
    holder: dict[str, str | None] = dict(fields)
    token = _context.set(holder)
    try:
        yield holder
    finally:
        _context.reset(token)


def set_tenant(tenant_id: str) -> None:
    """Record the authenticated tenant for the current request or job. No-op outside ``bind_context``."""
    holder = _context.get()
    if holder is not None:
        holder["tenant_id"] = tenant_id


def _current_fields() -> dict[str, str]:
    fields = {k: v for k, v in (_context.get() or {}).items() if v}
    span_context = trace.get_current_span().get_span_context()
    if span_context.is_valid:
        fields["trace_id"] = format(span_context.trace_id, "032x")
    return fields


# ---- logging --------------------------------------------------------------------------------------------------


class ScrubbingFilter(logging.Filter):
    """Replace the message, the traceback and the stack of a record with scrubbed text, and drop the raw args.
    The traceback stays (frames and exception text, scrubbed) in ``exc_text``; ``exc_info`` is dropped after it is
    rendered so no handler can render it again unscrubbed. Idempotent."""
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a bad format string must not lose the line
            message = str(record.msg)
        record.msg = scrub_text(message)
        record.args = None
        if record.exc_info and record.exc_info[0] is not None:
            try:
                rendered = logging.Formatter().formatException(record.exc_info)
            except Exception:  # noqa: BLE001 - keep at least the type name
                rendered = record.exc_info[0].__name__
            record.exc_text = scrub_text(rendered)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = scrub_text(record.exc_text)
        record.stack_info = scrub_text(record.stack_info) if record.stack_info else None
        return True
_FACTORY_MARK = "_dpe_scrubbing_factory"
_LIBRARY_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy", "httpx", "boto3", "botocore")
def _install_record_factory() -> None:
    """Scrub every record when it is created, whichever logger or handler it reaches (library loggers included)."""
    current = logging.getLogRecordFactory()
    if getattr(current, _FACTORY_MARK, False):
        return
    scrubber = ScrubbingFilter()
    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = current(*args, **kwargs)
        scrubber.filter(record)
        return record
    setattr(factory, _FACTORY_MARK, True)
    logging.setLogRecordFactory(factory)
def _route_library_loggers() -> None:
    """Send library loggers through the root handlers (JSON, scrubbed, OTel). uvicorn installs private handlers with
    ``propagate`` off; those are removed. Loggers that do not exist yet are created, which is harmless."""
    for name in _LIBRARY_LOGGERS:
        lib = logging.getLogger(name)
        for existing in list(lib.handlers):
            lib.removeHandler(existing)
        lib.propagate = True
        if not any(isinstance(f, ScrubbingFilter) for f in lib.filters):
            lib.addFilter(ScrubbingFilter())
_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def _extra_fields(record: logging.LogRecord) -> dict[str, Any]:
    return safe_attributes({k: v for k, v in record.__dict__.items() if k not in _RESERVED})


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, tenant_id, request_id or run_id, trace_id."""

    def format(self, record: logging.LogRecord) -> str:
        ScrubbingFilter().filter(record)  # idempotent; protects handlers that did not attach the filter
        payload: dict[str, Any] = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(), "logger": record.name, "message": record.msg,
        }
        payload.update(_current_fields())
        payload.update(_extra_fields(record))
        if record.exc_text:
            payload["exception"] = record.exc_text
        return json.dumps(payload, default=str)


class OtelLogHandler(logging.Handler):
    """Send log records to an OpenTelemetry ``LoggerProvider`` (the SDK ships no stdlib bridge in 1.46)."""

    def __init__(self, provider: LoggerProvider, level: int = logging.NOTSET) -> None:
        super().__init__(level)
        self._logger = provider.get_logger("dpe")
        self.addFilter(ScrubbingFilter())

    def emit(self, record: logging.LogRecord) -> None:
        try:
            body = record.msg if not record.exc_text else f"{record.msg}\n{record.exc_text}"
            attributes = {**_current_fields(), **_extra_fields(record), "logger": record.name}
            self._logger.emit(LogRecord(
                timestamp=int(record.created * 1e9), severity_text=record.levelname,
                severity_number=_SEVERITY.get(record.levelno // 10 * 10, SeverityNumber.INFO),
                body=body, attributes=attributes))
        except Exception:  # noqa: BLE001 - telemetry never breaks the caller
            self.handleError(record)


_MARK = "_dpe_telemetry_handler"
_SEVERITY = {10: SeverityNumber.DEBUG, 20: SeverityNumber.INFO, 30: SeverityNumber.WARN, 40: SeverityNumber.ERROR,
             50: SeverityNumber.FATAL}


def configure_logging(level: int = logging.INFO, handlers: list[logging.Handler] | None = None) -> None:
    """Install JSON logging on the root logger plus any extra handlers. Handlers installed by an earlier call are
    replaced; handlers added by anything else (a test harness, for example) are left alone."""
    stream = logging.StreamHandler()
    stream.setFormatter(JsonLogFormatter())
    stream.addFilter(ScrubbingFilter())
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _MARK, False):
            root.removeHandler(existing)
    for handler in [stream, *(handlers or [])]:
        setattr(handler, _MARK, True)
    for handler in [stream, *(handlers or [])]:
        root.addHandler(handler)
    if not any(isinstance(f, ScrubbingFilter) for f in root.filters):
        root.addFilter(ScrubbingFilter())
    _install_record_factory()
    _route_library_loggers()
    root.setLevel(level)


# ---- providers and instruments --------------------------------------------------------------------------------


def _version() -> str:
    version_file = Path(__file__).resolve().parents[2] / "VERSION"
    try:
        return version_file.read_text(encoding="utf-8").strip() or __version__
    except OSError:
        return __version__


def build_resource(service_name: str) -> Resource:
    return Resource.create({
        "service.name": service_name, "service.version": _version(),
        "deployment.environment": os.getenv("DPE_DEPLOYMENT_ENVIRONMENT", "local"),
    })


def _exporting(signal: str, env: Mapping[str, str]) -> bool:
    if env.get("OTEL_SDK_DISABLED", "").lower() == "true":
        return False
    return any(env.get(name) for name in _ENDPOINT_VARS[signal])


class Telemetry:
    """Tracer, meter and instruments of one process. Build with ``from_env`` or ``from_providers``."""

    def __init__(self, tracer_provider: TracerProvider | None = None, meter_provider: MeterProvider | None = None,
                 logger_provider: LoggerProvider | None = None) -> None:
        self.tracer_provider = tracer_provider
        self.meter_provider = meter_provider
        self.logger_provider = logger_provider
        self._tracer = (tracer_provider.get_tracer("dpe") if tracer_provider else trace.get_tracer("dpe"))
        meter = meter_provider.get_meter("dpe") if meter_provider else metrics.get_meter("dpe")
        self.http_requests = meter.create_counter("dpe.http.server.requests", description="HTTP requests")
        self.http_duration = meter.create_histogram("dpe.http.server.duration", unit="s",
                                                    description="HTTP request duration")
        self.jobs = {name: meter.create_counter(f"dpe.worker.jobs.{name}", description=f"Jobs {name}")
                     for name in ("claimed", "succeeded", "failed", "retried", "needs_review", "cancelled")}
        self.job_duration = meter.create_histogram("dpe.worker.job.duration", unit="s", description="Job duration")

    @classmethod
    def from_providers(cls, tracer_provider: TracerProvider | None = None, meter_provider: MeterProvider | None = None,
                       logger_provider: LoggerProvider | None = None) -> Telemetry:
        return cls(tracer_provider, meter_provider, logger_provider)

    @classmethod
    def from_env(cls, service_name: str, env: Mapping[str, str] | None = None) -> Telemetry:
        """OTLP/HTTP providers for the signals whose endpoint variable is set. Others stay no-ops."""
        env = os.environ if env is None else env
        resource = build_resource(service_name)
        tracer_provider = meter_provider = logger_provider = None
        try:
            if _exporting("traces", env):
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                from opentelemetry.sdk.trace.export import BatchSpanProcessor
                tracer_provider = TracerProvider(resource=resource)
                tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            if _exporting("metrics", env):
                from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
                from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
                meter_provider = MeterProvider(resource=resource,
                                               metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
            if _exporting("logs", env):
                from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
                from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
                logger_provider = LoggerProvider(resource=resource)
                logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        except Exception as exc:  # noqa: BLE001 - a bad endpoint setting must not stop the service
            logger.warning("telemetry setup failed (%s); continuing without export", type(exc).__name__)
        return cls(tracer_provider, meter_provider, logger_provider)

    @property
    def tracer(self) -> Any:
        return self._tracer

    def shutdown(self) -> None:
        for provider in (self.tracer_provider, self.meter_provider, self.logger_provider):
            if provider is not None:
                with contextlib.suppress(Exception):
                    provider.shutdown()

    @contextlib.contextmanager
    def span(self, name: str, attributes: Mapping[str, Any] | None = None,
             kind: SpanKind = SpanKind.INTERNAL) -> Iterator[Any]:
        """A current span with scrubbed attributes. An exception marks the span as error with scrubbed text and is
        re-raised; the raw exception is never recorded on the span."""
        with self._tracer.start_as_current_span(name, kind=kind, attributes=safe_attributes(attributes),
                                                record_exception=False, set_status_on_exception=False) as span:
            try:
                yield span
            except BaseException as exc:
                span.set_status(Status(StatusCode.ERROR, scrub_text(f"{type(exc).__name__}: {exc}")))
                raise


_current: Telemetry | None = None
_initialised: str | None = None
_INJECTED = "<injected>"


def get_telemetry() -> Telemetry:
    """The process telemetry. Without ``init_telemetry`` it uses the global (no-op) OpenTelemetry providers."""
    global _current
    if _current is None:
        _current = Telemetry()
    return _current


def set_telemetry(telemetry: Telemetry | None) -> None:
    """Install a ready-made ``Telemetry`` (tests inject in-memory exporters). ``init_telemetry`` keeps it."""
    global _current, _initialised
    _current = telemetry
    _initialised = _INJECTED if telemetry is not None else None


def init_telemetry(service_name: str, json_logs: bool = True) -> Telemetry:
    """Set up telemetry for one process: JSON logs always, OTLP export when the endpoint variables are set.
    Run telemetry (``dpe_obs.telemetry.RunTelemetry``) uses the global providers, so they are registered too."""
    global _initialised
    if _current is not None and _initialised in (service_name, _INJECTED):
        return _current
    telemetry = Telemetry.from_env(service_name)
    if telemetry.tracer_provider is not None:
        with contextlib.suppress(Exception):
            trace.set_tracer_provider(telemetry.tracer_provider)
    if telemetry.meter_provider is not None:
        with contextlib.suppress(Exception):
            metrics.set_meter_provider(telemetry.meter_provider)
    if json_logs:
        extra = [OtelLogHandler(telemetry.logger_provider)] if telemetry.logger_provider is not None else []
        configure_logging(handlers=extra)
    set_telemetry(telemetry)
    _initialised = service_name
    return telemetry
