"""Read via stdin in app container. Isolate Python spans from pool/network I/O."""

import json
import timeit
from statistics import median

from hindsight import Client
from hindsight.otel import HindsightPropagator, HindsightSampler, HindsightSpanProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF
from opentelemetry.trace import SpanKind


class Sink:
    identity = b"a" * 32

    def publish(self, *args):
        return True


client = Client(Sink())
proc = HindsightSpanProcessor(client)
provider = TracerProvider(
    resource=Resource.create({"service.name": "profile"}),
    sampler=HindsightSampler(ALWAYS_OFF),
    shutdown_on_exit=False,
)
tracer = provider.get_tracer("profile")
prop = HindsightPropagator(client)


def rpc():
    with tracer.start_as_current_span("call dependency", kind=SpanKind.CLIENT):
        pass


def measure(call):
    return median(timeit.repeat(call, repeat=5, number=2000)) * 1e6 / 2000


base = measure(rpc)
provider.add_span_processor(proc)
total = measure(rpc)
with tracer.start_as_current_span(
    "checkout", kind=SpanKind.SERVER, attributes={"path": "checkout"}
) as span:
    inject = measure(lambda: prop.inject({}))
    headers = {}
    prop.inject(headers)
    extract = measure(lambda: prop.extract(headers))
encode = measure(lambda: proc.on_end(span))
assert not proc.failures
print(
    json.dumps(
        {
            "unit": "us",
            "span": base,
            "with_processor": total,
            "encode_and_process": encode,
            "inject": inject,
            "extract": extract,
        },
        indent=2,
    )
)
