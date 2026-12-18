# Hindsight single-cluster design

Based on *The Benefit of Hindsight* §§4–7 and Appendix A. Start with three
FastAPI services in Compose. Move the same images to one isolated kind
cluster after measuring Compose. Multi-cluster routing is out of scope.

## Ownership and interfaces

| Module | Owns | Calls |
| --- | --- | --- |
| client/hindsight | Python 3.12 SDK, sampler, span processor, trigger detectors, propagation | local pool only |
| client/hindsight/pool.py | Nonblocking local IPC, raw event batching | Unix stream |
| internal/pool | Go stream receiver, drain and recycle | pool ABI |
| internal/agent | trace index, admission, eviction, late data, report scheduling | pool, stream and exporter |
| internal/coordinator | connected agent sessions, graph traversal and retry | control/v1 bidirectional gRPC |
| internal/report | decode selected records, annotate and export | OTLP/gRPC |
| cmd/{agent,coordinator} | process configuration, health, metrics and lifecycle | Go modules |
| demo | Python gateway → orders → inventory, synthetic faults and fan-out | SDK and HTTP |
| bench and tests | load driver, correctness checks and comparison | public HTTP interfaces |
| deploy | Compose and kind wiring | immutable app and Go images |

One agent per app replica. The agent generates a random instance ID
on startup. Multiple Python workers connect over a private Unix socket.

## Data path

The [local socket protocol](abi.md) uses length-prefixed frames and a
bounded receiver queue. The Python client drops on backpressure. Only
Go owns the trace storage. The default agent has 24,576 × 512 B slots.
The Go soft memory limit includes that 12 MiB payload pool.

Wrap the existing OTel sampler. Preserve sampled decisions and turn drops
into RECORD_ONLY at every participating hop. Record completed spans via a
SpanProcessor, including attributes, events, links and parent IDs. Preserve
W3C context. The SDK emits a head trigger for sampled requests. A separate
processor exporting the same spans would duplicate them. The low-level
API also accepts bytes. In-flight OTel spans that have not ended can be
lost on app crash. Watch allocation and serialization cost.

## Control and reporting

Agents identify themselves by cluster and random instance ID. They dial a
single coordinator using persistent bidirectional gRPC. No pod IP routing
or Kubernetes API access. Request and response headers carry neighboring
agent identities. Trust only internal hops. Strip external hints at ingress.
An upstream timeout before a response can hide a downstream replica.
Propagate active trigger state downstream. Send new breadcrumbs for a
triggered trace even after export. Bound traversal memory, deduplicate
cycles, and retry disconnected destinations within a deadline. No ordinary
trace payload or breadcrumb goes to the coordinator.

Keep whole local traces in LRU order. Recycle all unprotected buffers for
a victim at 80% pressure. Trigger admission protects the primary and
related IDs before async export. Remember triggered IDs after reporting.
Use per-reason token buckets for local admission, weighted fair reporting,
global and per-reason budgets and a common hash priority for group drops.
Remote collection bypasses local admission. Bound queue sizes, metadata
and retry age. Protect the app under downstream pressure. Completeness is
best effort under loss. The exporter reads only triggered payloads, adds
selection attributes and sends to a dedicated Collector → Jaeger pipeline.
Expose Prometheus metrics, readiness and liveness. Limit demo listeners
to localhost on the host. Production requires authenticated transport and
restricted network access.

## Acceptance protocol decided before implementation

* Compare disabled tracing and Hindsight at 100% local recording and 1%
  head sampling. Use the same three services, payload and HTTP stack.
  Primary workload is closed loop, 16 concurrent users, a 10 ms simulated
  inventory I/O, warmed connections, alternating runs, median of at least
  five runs per mode. Require throughput loss and p99 increase each <5%,
  zero unexpected HTTP errors. Also report zero-delay stress separately.
  Report raw samples and run settings, including failures. No extrapolation
  to production or claim of matching the paper's C implementation.
* Measure the mean 32-byte low-level tracepoint cost in the Python
  container (<1 µs, successful writes only). Separate OTel overhead from
  this microbenchmark. Compare buffer sizes. Check CPU, RSS, buffer
  utilization, drop counters and ≥10 s empirical retention under primary load.
* Measure trigger-to-last-agent protection p99 <50 ms on the single host.
  Check 100% complete triggered graphs under normal load via Jaeger.
  At 0% head sampling verify no ordinary payload exports, exact span
  identities and parent links, head/error/slow/lateral triggers, fan-out,
  late records and eviction. Exercise collector outage, full pool,
  disconnected coordinator, restarts and trigger storms separately.
* Keep a commit for each milestone and measured iteration. Use local
  kubeconfig isolation, load images into a dedicated kind cluster, test
  replica routing and repeat demo assertions. Provide start, inspect,
  rerun and teardown commands.

## Revised deployment constraints

The original protocol above remains the baseline for comparison. The
current client ships as a pure Python wheel, with standard prebuilt
dependencies and no GC tuning. Both Go services build with CGO disabled.
No application compiler or privileged container is required.

The revised retention budget allows evicting unselected traces before
10 seconds. The compact pool keeps 100% local recording and reserves
20% of its slots for bursts and protected traces. A two-span request that
uses two slots at 1,300 requests/s yields roughly 7.6 seconds of history
(24,576 × 0.8 ÷ 2 ÷ 1,300). Fragmentation, load and triggers change that
window. The 30-second trigger TTL controls late arrivals after selection.
It cannot recover records already evicted. Check five-second recovery
under load and run the age sweep separately to observe the cutoff.
