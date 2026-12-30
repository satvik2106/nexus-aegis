"""OpenTelemetry traces and logs, exported over OTLP/HTTP.

Off unless NEXUS_OTLP_ENDPOINT is set; the tracer calls elsewhere are then no-ops.
Spans and log records carry identifiers and names, never prompts, request bodies or credentials.
"""

import structlog
from opentelemetry import trace

from app.core.config import get_settings

tracer = trace.get_tracer("nexus")
_log_emitter = None
LEVELS = {"debug": 5, "info": 9, "warning": 13, "error": 17, "critical": 21}
EXPORTED_TYPES = (str, int, float, bool)


def export_log(_logger, method: str, event: dict) -> dict:
    """structlog processor: copies each event to the OTLP log pipeline when one is configured."""
    if _log_emitter is not None:
        from opentelemetry._logs import SeverityNumber

        _log_emitter.emit(
            body=str(event.get("event", "")), severity_text=method.upper(),
            severity_number=SeverityNumber(LEVELS.get(method, 9)),
            attributes={k: v for k, v in event.items() if k != "event" and isinstance(v, EXPORTED_TYPES)})
    return event


def configure_logging() -> None:
    structlog.configure(processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,
        export_log,
        structlog.processors.JSONRenderer(),
    ])


def configure_telemetry(service_name: str) -> bool:
    """Returns whether export was switched on."""
    global _log_emitter
    endpoint = get_settings().otlp_endpoint
    if not endpoint:
        return False
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    from app.core.db import get_engine

    resource = Resource.create({"service.name": service_name, "service.namespace": "nexus-aegis"})
    base = endpoint.rstrip("/")
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
    trace.set_tracer_provider(provider)
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{base}/v1/logs")))
    _log_emitter = logs.get_logger("nexus")
    HTTPXClientInstrumentor().instrument()
    SQLAlchemyInstrumentor().instrument(engine=get_engine().sync_engine)
    return True
