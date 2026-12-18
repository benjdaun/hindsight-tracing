import asyncio

import pytest
from hindsight import Client
from hindsight.detectors import Category, Percentile, TriggerSet
from hindsight.otel import HindsightPropagator, HindsightSampler, HindsightSpanProcessor
from hindsight.pool import BREADCRUMB, OTLP, RAW, TRIGGER
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import (
    ALWAYS_OFF,
    ALWAYS_ON,
    Decision,
    ParentBased,
)


class Fake:
    def __init__(self, identity=b"a" * 32):
        self.records = []
        self.identity = identity

    def writer(self, tid):
        return None

    def publish(self, tid, kind, data=b"", extra=b""):
        self.records.append((tid, kind, data, extra))
        return True


def provider(c, base=ALWAYS_OFF):
    p = TracerProvider(
        sampler=HindsightSampler(ParentBased(base)), shutdown_on_exit=False
    )
    p.add_span_processor(HindsightSpanProcessor(c))
    return p.get_tracer("test")


def test_head_and_retroactive():
    c = Client(Fake())
    t = provider(c)
    with t.start_as_current_span("ordinary", attributes={"ok": True}) as span:
        assert span.is_recording() and not span.context.trace_flags.sampled
    assert [x[1] for x in c.pool.records] == [OTLP]
    span = (
        ExportTraceServiceRequest.FromString(c.pool.records[0][2])
        .resource_spans[0]
        .scope_spans[0]
        .spans[0]
    )
    assert span.attributes[0].value.bool_value
    with pytest.raises(ValueError), t.start_as_current_span("failed"):
        raise ValueError("expected")
    assert c.pool.records[-1][3] == b"exception"
    with provider(c, ALWAYS_ON).start_as_current_span("head"):
        assert c.pool.records[-1][3] == b"head"
    assert (
        HindsightSampler(ALWAYS_OFF, 0).should_sample(None, 1, "x").decision
        == Decision.DROP
    )


def test_propagation():
    a, b = Client(Fake()), Client(Fake(b"b" * 32))
    with (
        provider(a).start_as_current_span("a") as s,
        a.trace(s.context.trace_id.to_bytes(16)),
    ):
        a.trigger("custom")
        headers = {}
        HindsightPropagator(a).inject(headers)
        ctx = HindsightPropagator(b).extract(headers)
        assert b.pool.records[0][1:] == (BREADCRUMB, b"", a.pool.identity)
        assert b.pool.records[1][3] == b"custom"
        with provider(b).start_as_current_span("b", context=ctx) as child:
            assert child.parent.span_id == s.context.span_id
            assert child.context.trace_id == s.context.trace_id


def test_tasks():
    c = Client(Fake())

    async def worker(i):
        with c.trace(i.to_bytes(16)):
            await asyncio.sleep(0)
            c.tracepoint(bytes([i]))

    async def main():
        await asyncio.gather(*(worker(i) for i in range(1, 201)))

    asyncio.run(main())
    assert c.current is None
    assert all(
        tid[-1:] == data and kind == RAW for tid, kind, data, _ in c.pool.records
    )


def test_lateral_and_windows():
    c = Client(Fake())
    g = TriggerSet(c, Percentile(99, 4, 3), "queue", 2)
    for i in range(1, 6):
        assert not g.sample(i.to_bytes(16), 1)
    assert g.sample((6).to_bytes(16), 50)
    assert c.pool.records[-1][1:] == (
        TRIGGER,
        (4).to_bytes(16) + (5).to_bytes(16),
        b"queue",
    )
    rare = Category(0.1, 3, 2)
    assert not rare("a") and not rare("a") and rare("b")
    for i in range(10):
        rare(i)
    assert len(rare.counts) == 3


def test_direct_recorder():
    from hindsight.direct import HTTPRecorder
    from hindsight.pool import SPAN
    from opentelemetry.proto.trace.v1.trace_pb2 import Span

    a, b = Client(Fake()), Client(Fake(b"b" * 32))
    headers = {}
    with HTTPRecorder(a).server("entry") as parent:
        with parent.child() as child:
            child.inject(headers)
            with HTTPRecorder(b).server("remote", headers) as remote:
                remote.record_exception(ValueError("fault"))
    assert headers["traceparent"].endswith("-00")
    assert b.pool.records[0][1] == BREADCRUMB
    assert b.pool.records[-1][3] == b"exception"
    pb = Span.FromString(next(row[2] for row in b.pool.records if row[1] == SPAN))
    assert pb.parent_span_id == child.id and pb.trace_id == parent.trace_id
    assert pb.events[0].name == "exception"
    assert pb.end_time_unix_nano >= pb.start_time_unix_nano
