"""Optional direct HTTP recorder for explicitly instrumented Python handlers.

This small API emits standard protobuf Spans. The agent adds ResourceSpans
and scope metadata after selection. Use the OTel processor for arbitrary
instrumentation, links, complex attributes and custom sampling policies.
"""

import os
import time
import traceback

from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status
from opentelemetry.trace import StatusCode, get_current_span

from .otel import HindsightPropagator
from .pool import SPAN


class HTTPRecorder:
    def __init__(self, client, head_rate=0.0, slow_ms=0):
        if not 0 <= head_rate <= 1:
            raise ValueError("invalid sampling probability")
        self.threshold = round(head_rate * (1 << 64))
        self.client = client
        self.propagator = HindsightPropagator(client)
        self.slow_ns = int(slow_ms * 1_000_000)

    def server(self, name, headers=None, attributes=None):
        parent = None
        if headers:
            ctx = self.propagator.w3c.extract(headers)
            parent = get_current_span(ctx).get_span_context()
        if parent and parent.is_valid:
            tid = parent.trace_id.to_bytes(16)
            pid = parent.span_id.to_bytes(8)
            sampled = parent.trace_flags.sampled
            state = parent.trace_state.to_header()
        else:
            tid = os.urandom(16)
            pid = b""
            sampled = int.from_bytes(tid[8:]) < self.threshold
            state = ""
        span = HTTPSpan(self, name, Span.SPAN_KIND_SERVER, tid, pid, sampled, state)
        if attributes:
            for key, value in attributes.items():
                attr = span.pb.attributes.add()
                attr.key = key
                attr.value.string_value = value
        if headers and pid:
            self.propagator.receive(headers, tid)
        if sampled:
            self.client.trigger("head", tid)
        return span


class HTTPSpan:
    __slots__ = ("recorder", "pb", "trace_id", "id", "sampled", "start", "state")

    def __init__(self, recorder, name, kind, tid, parent, sampled, state):
        self.recorder = recorder
        self.trace_id = tid
        self.id = os.urandom(8)
        self.sampled = sampled
        self.start = time.time_ns()
        self.state = state
        self.pb = Span(
            name=name,
            kind=kind,
            trace_id=tid,
            span_id=self.id,
            parent_span_id=parent,
            trace_state=state,
            start_time_unix_nano=self.start,
            flags=0x100
            | (0x200 if parent and kind == Span.SPAN_KIND_SERVER else 0)
            | sampled,
        )

    def child(self, name="call dependency"):
        return HTTPSpan(
            self.recorder,
            name,
            Span.SPAN_KIND_CLIENT,
            self.trace_id,
            self.id,
            self.sampled,
            self.state,
        )

    def inject(self, headers):
        headers["traceparent"] = (
            f"00-{self.trace_id.hex()}-{self.id.hex()}-0{int(self.sampled)}"
        )
        if self.state:
            headers["tracestate"] = self.state
        self.recorder.propagator.inject_hints(headers)

    def record_exception(self, exc):
        event = self.pb.events.add(name="exception", time_unix_nano=time.time_ns())
        for key, value in (
            ("exception.type", type(exc).__name__),
            ("exception.message", str(exc)),
            ("exception.stacktrace", "".join(traceback.format_exception(exc))),
        ):
            event.attributes.add(key=key).value.string_value = value
        self.pb.status.code = Status.STATUS_CODE_ERROR

    def set_status(self, code, message=""):
        self.pb.status.code = code.value
        self.pb.status.message = message

    def __enter__(self):
        return self

    def __exit__(self, typ, exc, tb):
        if exc is not None:
            self.record_exception(exc)
        pb = self.pb
        pb.end_time_unix_nano = max(self.start, time.time_ns())
        client = self.recorder.client
        client.pool.publish(self.trace_id, SPAN, pb.SerializeToString())
        if pb.status.code == StatusCode.ERROR.value:
            client.trigger("exception", self.trace_id)
        elif (
            self.recorder.slow_ns
            and pb.end_time_unix_nano - self.start >= self.recorder.slow_ns
        ):
            client.trigger("slow", self.trace_id)
