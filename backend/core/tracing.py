"""OpenTelemetry tracing configuration and propagation helpers shared by OSS processes."""

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


def configure_tracing(default_service_name: str) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({
        "service.name": os.getenv("OTEL_SERVICE_NAME", default_service_name),
    }))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))
    trace.set_tracer_provider(provider)
    return provider


def inject_trace_headers(correlation_id: str | None = None, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return W3C trace-context headers with optional correlationId and extra headers."""
    headers: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(headers)
    if correlation_id:
        headers["correlationId"] = correlation_id
    if extra:
        headers.update(extra)
    return headers


def enrich_span(span, **attributes) -> None:
    """Attach non-null OSS data and state attributes to a recording OpenTelemetry span."""
    if span is None or not span.is_recording():
        return
    for key, value in attributes.items():
        if value is None:
            continue
        if isinstance(value, (bool, int, float, str)):
            span.set_attribute(key, value)
        elif isinstance(value, (list, tuple)):
            span.set_attribute(key, ",".join(str(v) for v in value))
        else:
            span.set_attribute(key, str(value))
