from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from hindsight.encoding import Encoder


def test_equivalent_to_opentelemetry():
    encoder = Encoder()
    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    remote = TraceContextTextMapPropagator().extract(
        {"traceparent": f"00-{'a' * 32}-{'b' * 16}-01"}
    )
    for name in ("a", "b"):
        tracer = provider.get_tracer(name)
        for kind in SpanKind:
            with tracer.start_as_current_span(
                "parent", kind=kind, context=remote, attributes={"http.route": "/items"}
            ) as span:
                with tracer.start_as_current_span("child", kind=kind):
                    pass
            with tracer.start_as_current_span("root", kind=kind, attributes={"x": "y"}):
                pass
        with tracer.start_as_current_span("complex", attributes={"count": 7}) as span:
            span.set_status(StatusCode.ERROR, "failed")
            span.add_event("event")
        with tracer.start_as_current_span("numeric", attributes={"count": 7}):
            pass
    for span in exporter.get_finished_spans():
        expected = encode_spans((span,)).SerializeToString()
        assert encoder.encode(span) == expected, span
