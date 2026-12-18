"""Fast path for ordinary spans. Keep the pinned SDK encoder as the reference."""

from threading import local

from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.trace.v1.trace_pb2 import SpanFlags
from opentelemetry.trace import StatusCode

HAS_REMOTE = SpanFlags.SPAN_FLAGS_CONTEXT_HAS_IS_REMOTE_MASK
REMOTE = SpanFlags.SPAN_FLAGS_CONTEXT_IS_REMOTE_MASK


class Encoder(local):
    # Cache only the most recent resource and scope per thread. Never retain
    # an arena containing request-specific attributes or span identifiers.
    resource = scope = envelope = None

    def encode(self, span):
        ctx = span.context
        if (
            span.events
            or span.links
            or ctx.trace_state
            or span.status.status_code != StatusCode.UNSET
            or span.dropped_attributes
            or span.dropped_links
            or span.dropped_events
        ):
            return encode_spans((span,)).SerializeToString()
        if (
            span.resource is not self.resource
            or span.instrumentation_scope is not self.scope
        ):
            request = encode_spans((span,))
            data = request.SerializeToString()
            request.resource_spans[0].scope_spans[0].ClearField("spans")
            self.envelope = request.SerializeToString()
            self.resource = span.resource
            self.scope = span.instrumentation_scope
            return data

        request = ExportTraceServiceRequest.FromString(self.envelope)
        dest = request.resource_spans[0].scope_spans[0].spans.add()
        dest.trace_id = ctx.trace_id.to_bytes(16)
        dest.span_id = ctx.span_id.to_bytes(8)
        parent = span.parent
        if parent:
            dest.parent_span_id = parent.span_id.to_bytes(8)
        dest.flags = HAS_REMOTE | (REMOTE if parent and parent.is_remote else 0)
        dest.name = span.name
        # OTel Python enum starts at INTERNAL=0. OTLP reserves zero for UNSPECIFIED.
        dest.kind = span.kind.value + 1
        dest.start_time_unix_nano = span.start_time
        dest.end_time_unix_nano = span.end_time
        dest.status.SetInParent()
        for key, value in span.attributes.items():
            if not isinstance(value, str):
                return encode_spans((span,)).SerializeToString()
            attr = dest.attributes.add()
            attr.key = key
            attr.value.string_value = value
        return request.SerializeToString()
