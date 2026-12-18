# Using the Python SDK with existing instrumentation

Install the local package with Python 3.12. Workers share a private
[socket directory](abi.md) with the Go agent. Configure the provider **before**
loading auto-instrumentation. Keep existing tracer calls, service resources
and W3C trace IDs.

```python
from hindsight import Client, Pool
from hindsight.otel import HindsightPropagator, HindsightSampler, HindsightSpanProcessor
from opentelemetry import propagate, trace
from opentelemetry.baggage.propagation import W3CBaggagePropagator
from opentelemetry.propagators.composite import CompositePropagator
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

client = Client(Pool("/run/hindsight/pool"))
existing = ParentBased(TraceIdRatioBased(0.01))
provider = TracerProvider(
    resource=Resource.create({"service.name": "orders"}),
    sampler=HindsightSampler(existing),
)
provider.add_span_processor(HindsightSpanProcessor(client, slow_ms=250))
trace.set_tracer_provider(provider)
internal = HindsightPropagator(client)
propagate.set_global_textmap(CompositePropagator([internal, W3CBaggagePropagator()]))
```

Apply the custom propagator only within a trusted network. Strip
`hindsight-*` headers on public ingress and egress. For a mixed public and
internal service use explicit propagators per hop as in `demo/app.py`.
Untrusted callers can otherwise manufacture triggers. The default integration
does not automatically hook HTTP **responses**. To discover callees from
upstream triggers add the following to the framework adapter.

* In a receiving service, use `internal.extract(request.headers)` before
  starting the server span. Most OTel instrumentation already invokes the
  configured propagator. Do this once. Use `with client.trace(tid):` to
  bind raw events and outgoing selection hints to the current request.
* In a client span, `internal.inject(headers)` adds W3C context and the
  caller's breadcrumb. Pass the headers through all proxies.
* On the response, the callee calls `internal.inject_hints(headers)`.
  The caller calls `internal.receive(response.headers, tid)` with the
  original trace ID as 16 bytes. This also handles multiple concurrent
  branches. Use a case-insensitive carrier for HTTP.
* Call `client.trigger("billing", tid)` at any time before eviction.
  Inside a bound request, omit tid. For a collection group use
  `client.trigger("queue", tid, lateral=prior_ids)`. Up to 100 related
  IDs travel together. The return value confirms local publication only.

## Semantics and limits

* The wrapped sampler keeps RECORD_AND_SAMPLE and turns otherwise dropped
  spans into RECORD_ONLY by default, including children of unsampled
  remote parents. The original sampled flag stays intact. The sidecar
  exports on a head trigger, error status, exception event, latency
  threshold, or custom selection. The agent sends OTLP directly to a
  dedicated Collector pipeline. A second BatchSpanProcessor or downstream
  probabilistic sampler could duplicate or discard selected data.
* All participating services must record a given ID. A nonparticipating
  hop can break traversal. W3C context alone cannot recover spans already
  discarded by its SDK. Sampling set in a remote policy is preserved only
  if the app's configured sampler actually implements that policy.
* The low-level API accepts bytes. `tracepoint(payload, parent=span_id)`
  takes the optional 8-byte parent ID. Large payloads may span many slots.
  Use a context manager or always pair begin/end. To make prior events
  visible immediately use `client.flush()`. Completed OTel spans publish
  on end. In-flight spans and unflushed raw events can be lost on crash.
* Trigger detection does not require a backend span query. Instantiate
  the sliding-window detectors **once** per metric or category. For example,
  wrap `Percentile(99, window=1000, warmup=100)` in
  `TriggerSet(client, detector, "queue", previous=10)`, then call
  `sample(tid, wait_ms)` on dequeue. Category detectors use the previous
  window's frequency. Low-volume categories require adequate warmup.
* Respect sensitive-data policies. All recorded attributes temporarily
  live in agent memory and can be exported later. Avoid recording secrets
  and personal data. Use metrics for unbiased counts and percentiles.
  The selected traces deliberately overrepresent failures.
