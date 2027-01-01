# Hindsight

Retroactive distributed tracing for Python 3.12 with Go sidecars and a Go
coordinator. Each checkout visits gateway → orders → inventory. Recording
is on for every request. The demo head sampling rate is zero. An inventory
exception is handled locally, yet all five spans appear together in Jaeger.

## Run it

From this directory, use Docker Desktop with Linux containers, Make and
Python 3.12. The builds install their own dependencies. The Hindsight
wheel contains only Python. Docker installs third-party wheels, including
compiled dependencies, from the package index. Go builds with CGO disabled.
No custom native code or Python GC tuning is required.

```sh
make demo       # Build, start Compose and verify 12 complete Jaeger graphs
make explore    # Choose 1 to record, then 2 to recover that exact request
```

[Jaeger](http://127.0.0.1:16686) ·
[Trigger an exception](http://127.0.0.1:18000/demo/error) ·
[Coordinator observations](http://127.0.0.1:19090/observations) ·
[Gateway agent state](http://127.0.0.1:19091/state)

The menu prints links to verified traces. Use 3 for an exception, 4 for a
slow lookup, 5 for fan-out and 6 for a group of related requests. Use
`make check` to rerun assertions. `make down` removes this Compose project,
including its ephemeral traces.

## Monitor the Compose demo in Grafana

Run `make monitor` for the Compose stack, Prometheus, Grafana and continuous
demo traffic. Grafana refreshes every five seconds with 30-second rate windows.

- [Trace collection](http://127.0.0.1:13000/d/hs-traces/hindsight-c2b7-trace-collection)
  counts ordinary requests separately from collected traces. The demo sends
  17 normal, one explicitly head-sampled, one error and one slow request per
  cycle. The normal head sampling rate stays at zero. Manual recovery can
  collect a previously ordinary request.
- [Recovery pipeline](http://127.0.0.1:13000/d/hs-pipeline/hindsight-c2b7-recovery-pipeline)
  follows the three agents, coordinator, breadcrumb routing, Collector and
  Jaeger. A trigger group can include multiple traces. Agent records can
  contain multiple spans. Collector delivery metrics count spans.

Totals start at each process restart. Collection counts one gateway server
span on successful OTLP acknowledgment, including each related queue trace.
The demo uses one gateway span per trace. A partial trace can still include
that span. Unknown selection reasons share the other bucket.

Use `docker compose --profile monitor stop traffic` before benchmarks.
Run `make down` to remove the demo and monitoring stack.

## Watch a trace move through the system

With Compose or kind running, run `make flow` and open the
[flow dashboard](http://127.0.0.1:19100). The service graph shows
a steady stream of blue requests while the page is visible. Occasional
inventory errors and slow lookups add coral pulses alongside that stream. Pause traffic or select a recent anomaly
to inspect exact breadcrumb hops, protection reports, and the Jaeger waterfall.
For manual recovery, click **Record request**, then **Recover request**.
The Collector path lights up when Jaeger confirms the forwarded spans.

## Run the isolated kind demo

Also requires kind, kubectl, OpenSSL and Docker with platform-specific
image save support. Tested with kind 0.31, Docker 29 and Kubernetes 1.35.
The cluster has two nodes. Keep roughly 8 GiB available to Docker.

```sh
make kind-demo     # Build, create or update hindsight, then exercise both nodes
make kind-explore  # Same menu, using the kind ports
make kind-status
```

[Kind Jaeger](http://127.0.0.1:26686) ·
[Kind gateway](http://127.0.0.1:28000/demo/error) ·
[Kind observations](http://127.0.0.1:29090/observations)

The dedicated kubeconfig is `.local/kind-config`. No default context switch
is required. `make kind-check` verifies the demo and 48 additional traces
across the gateway, two orders replicas and two inventory replicas. Each
pod has a dedicated memory-backed emptyDir. The sidecars maintain outbound
mTLS streams to one coordinator. No per-agent Service is needed. Use
`make kind-down` before deleting this checkout to remove only its cluster.

## Implementation

```mermaid
flowchart LR
    subgraph Pod["Per-service pod / host (gateway, orders, inventory)"]
        App["Python 3.12 app + Hindsight SDK"]
        Agent["Go sidecar agent (12 MiB slot pool)"]
        App -- "nonblocking Unix socket (pool.sock)" --> Agent
    end
    Coord["Go coordinator"]
    Col["OTel Collector"]
    Jaeger["Jaeger"]
    Agent <-- "bidirectional gRPC (triggers & breadcrumbs)" --> Coord
    Agent -- "OTLP/gRPC (selected traces only)" --> Col
    Col --> Jaeger
```

| Directory | Responsibility |
| --- | --- |
| client | Python SDK, OTel adapter, automatic triggers and nonblocking Unix socket writer |
| demo | Three FastAPI roles with injected faults |
| internal/pool | Go memory owner and buffer recycling |
| internal/agent | Index, whole-trace LRU, admission, priority and weighted reporting |
| control/v1, internal/coordinator | Protobuf, agent registry and recursive trigger routing |
| internal/report | Lazy OTLP export to Collector and Jaeger |
| cmd | Go executable entry points and closed-loop load generator |
| deploy, tests, bench | Infrastructure, acceptance tests and reproducible measurements |

Read the [documentation index](docs/README.md), including the
[design](docs/design.md), [socket protocol](docs/abi.md),
[OpenTelemetry guide](docs/opentelemetry.md),
[configuration reference](docs/configuration.md), and
[SLO trigger proposal](docs/proposals/slo-triggers.md). Run `make help` for a
summary of common Make targets. The demo defaults to the full SDK processor.
Use `RECORDER=direct make demo` to try the alternative manual HTTP recorder.
It supports string attributes, errors and W3C propagation. Use the standard
processor for existing OpenTelemetry APIs.

The compact [direct HTTP comparison](bench/results/11-compact-direct.jsonl)
met the original latency and throughput goals in five paired Compose trials
(1.65% higher p99, 1.16% less throughput). The [full SDK](bench/results/10-notes.md)
missed the p99 goal. Use `RECORDER=direct make monitor` to run the
direct recorder with Grafana or `RECORDER=direct make bench` to compare it.

## Verification

With Go 1.26 and uv, run `make install`, `make test` and
`make lint`. With Docker running, `make resilience` deliberately stops and
restarts selected demo services. `make quality` checks control latency,
100 complete graphs and 5-second recall under load. `make bench` compares
1% head sampling against tracing disabled and writes to `.local/benchmark*`.
Run `make demo` afterwards to return to the 0% demo policy.

See the [performance guide](docs/performance.md) for measured costs,
[raw results](bench/results) and the effect of socket batching.
With synthetic traffic paused and the demo at 0% head sampling, run
`python3.12 bench/recall.py` for a recovery sweep from 1 to 12 seconds.
To try a larger history, run
`POOL_SLOTS=65536 SLOT_BYTES=2048 RECALL_SECONDS=10 make quality`.

## Boundaries

Up to 64 connected worker threads per sidecar. Each agent defaults
to 24,576 × 512 B slots. A missing or full agent can drop records without
waiting for capacity. Collection is best effort. Eviction, a missed
response breadcrumb, pod replacement or exporter failure can leave gaps.
Retention is load-dependent. Trigger state lasts 30 seconds. Jaeger uses
memory storage. The terminal demo and diagnostic endpoints are for trusted
local use. Compose uses plaintext. Kind authenticates the control stream
with a local CA and shared agent certificate, with plaintext OTLP inside
the cluster. Network policy enforcement depends on the CNI. This is a
single-cluster demo without coordinator HA or cross-cluster routing.
