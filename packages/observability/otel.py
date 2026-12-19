"""Optional OpenTelemetry trace export, activated only when OTEL_EXPORTER_OTLP_ENDPOINT is set."""

import logging
import os
from typing import Any, Optional

logger = logging.getLogger("observability.otel")


def configure_otel(service_name: str, app: Optional[Any] = None) -> bool:
    """Configure OTLP trace export when `OTEL_EXPORTER_OTLP_ENDPOINT` is configured.

    Returns True if tracing was activated, False otherwise.
    """
    endpoint = (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
    if not endpoint:
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)

        if app is not None:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app)

        logger.info("OpenTelemetry tracing enabled for %s -> %s", service_name, endpoint)
        return True
    except ImportError as exc:
        logger.warning("OTEL_EXPORTER_OTLP_ENDPOINT is set, but OpenTelemetry packages are missing: %s", exc)
        return False
