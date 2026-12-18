"""Use this processor as the only export path. No per-span network I/O."""

from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.propagators.textmap import (
    TextMapPropagator,
    default_getter,
    default_setter,
)
from opentelemetry.sdk.trace import SpanProcessor
from opentelemetry.sdk.trace.sampling import Decision, Sampler, SamplingResult
from opentelemetry.trace import StatusCode, get_current_span
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .pool import OTLP


class HindsightSampler(Sampler):
    def __init__(self, delegate, record_fraction=1.0):
        if not 0 <= record_fraction <= 1:
            raise ValueError("invalid recording fraction")
        self.delegate = delegate
        self.limit = int(record_fraction * (1 << 64))

    def should_sample(
        self,
        parent_context,
        trace_id,
        name,
        kind=None,
        attributes=None,
        links=None,
        trace_state=None,
    ):
        result = self.delegate.should_sample(
            parent_context, trace_id, name, kind, attributes, links, trace_state
        )
        if result.decision != Decision.DROP or trace_id >> 64 >= self.limit:
            return result
        return SamplingResult(
            Decision.RECORD_ONLY, result.attributes or attributes, result.trace_state
        )

    def get_description(self):
        return f"Hindsight({self.delegate.get_description()})"


class HindsightSpanProcessor(SpanProcessor):
    def __init__(self, client, slow_ms=0):
        self.client = client
        self.slow_ns = int(slow_ms * 1e6)
        self.failures = 0

    def on_start(self, span, parent_context=None):
        if span.context.trace_flags.sampled and (
            not span.parent or span.parent.is_remote
        ):
            self.client.trigger("head", span.context.trace_id.to_bytes(16))

    def on_end(self, span):
        try:
            tid = span.context.trace_id.to_bytes(16)
            data = encode_spans((span,)).SerializeToString()
            self.client.pool.publish(tid, OTLP, data)
            if span.status.status_code == StatusCode.ERROR or any(
                event.name == "exception" for event in span.events
            ):
                self.client.trigger("exception", tid)
            elif self.slow_ns and span.end_time - span.start_time >= self.slow_ns:
                self.client.trigger("slow", tid)
        except Exception:  # noqa: BLE001 - isolate third-party serializers
            # A malformed attribute or unavailable sidecar must not change
            # the result of user code running inside an OTel context manager.
            self.failures += 1


class HindsightPropagator(TextMapPropagator):
    """Install only on trusted internal hops. Use W3C alone at ingress."""

    def __init__(self, client):
        self.client = client
        self.w3c = TraceContextTextMapPropagator()

    @property
    def fields(self):
        return self.w3c.fields | {"hindsight-breadcrumb", "hindsight-triggered"}

    def inject(self, carrier, context=None, setter=default_setter):
        self.w3c.inject(carrier, context, setter)
        self.inject_hints(carrier, setter)

    def inject_hints(self, carrier, setter=default_setter):
        identity = self.client.pool.identity
        if identity:
            setter.set(carrier, "hindsight-breadcrumb", identity.hex())
        current = self.client.current
        if current and current.reason:
            setter.set(carrier, "hindsight-triggered", current.reason)

    def extract(self, carrier, context=None, getter=default_getter):
        ctx = self.w3c.extract(carrier, context or Context(), getter)
        sc = get_current_span(ctx).get_span_context()
        if sc.is_valid:
            self.receive(carrier, sc.trace_id.to_bytes(16), getter)
        return ctx

    def receive(self, carrier, tid, getter=default_getter):
        addresses = getter.get(carrier, "hindsight-breadcrumb")
        if addresses and len(addresses[0]) == 64:
            try:
                self.client.breadcrumb(bytes.fromhex(addresses[0]), tid)
            except ValueError:
                pass
        reasons = getter.get(carrier, "hindsight-triggered")
        if reasons and 0 < len(reasons[0]) <= 32:
            try:
                self.client.trigger(reasons[0], tid)
            except ValueError:
                pass
