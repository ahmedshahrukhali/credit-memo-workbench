"""OpenTelemetry tracing setup for Credit-Memo-Workbench pipeline stages."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

_SPAN_EXPORTER: InMemorySpanExporter | None = None
_CONFIGURED_MODE: str | None = None


def configure_telemetry(
    service_name: str = "credit-memo-workbench",
    exporter_mode: str = "memory",
) -> InMemorySpanExporter | None:
    """Configure OpenTelemetry TracerProvider once per process."""
    global _SPAN_EXPORTER, _CONFIGURED_MODE
    if _CONFIGURED_MODE is not None:
        return _SPAN_EXPORTER

    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)

    if exporter_mode == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        _SPAN_EXPORTER = None
    elif exporter_mode == "memory":
        _SPAN_EXPORTER = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_SPAN_EXPORTER))
    else:
        _SPAN_EXPORTER = None

    trace.set_tracer_provider(provider)
    _CONFIGURED_MODE = exporter_mode
    return _SPAN_EXPORTER


def get_tracer(name: str = "credit_memo_workbench") -> trace.Tracer:
    """Return an OpenTelemetry tracer, initializing default memory telemetry if needed."""
    if _CONFIGURED_MODE is None:
        configure_telemetry()
    return trace.get_tracer(name)


def get_recorded_spans() -> list[dict[str, Any]]:
    """Return summary dictionaries of spans recorded in memory (if memory exporter active)."""
    if _SPAN_EXPORTER is None:
        return []
    spans = []
    for span in _SPAN_EXPORTER.get_finished_spans():
        duration_ms = 0.0
        if span.end_time and span.start_time:
            duration_ms = round((span.end_time - span.start_time) / 1_000_000, 3)
        spans.append(
            {
                "name": span.name,
                "attributes": dict(span.attributes or {}),
                "duration_ms": duration_ms,
            }
        )
    return spans


@contextmanager
def traced_stage(
    stage_name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[trace.Span]:
    """Context manager wrapping a workbench pipeline stage in an OpenTelemetry span."""
    tracer = get_tracer()
    start = time.perf_counter()
    with tracer.start_as_current_span(f"workbench.{stage_name}") as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        try:
            yield span
        finally:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
            span.set_attribute("stage.latency_ms", elapsed_ms)
