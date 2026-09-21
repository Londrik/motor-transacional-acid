from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter
)
from opentelemetry.sdk.resources import Resource

_provider: TracerProvider | None = None

def get_or_create_tracer_provider(service_name: str = "projeto-a-engine") -> TracerProvider:
    global _provider
    if _provider is None:
        resource = Resource.create({"service.name": service_name})
        _provider = TracerProvider(resource=resource)
        _provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(_provider)
    return _provider

def register_span_exporter(exporter: SpanExporter):
    provider = get_or_create_tracer_provider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

def get_tracer(service_name: str = "projeto-a-engine") -> trace.Tracer:
    get_or_create_tracer_provider(service_name)
    return trace.get_tracer(service_name)
