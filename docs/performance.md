# Hindsight performance and implementation

## Python and Go build

The client wheel is `py3-none-any`. The [image build](../deploy/Python.Dockerfile)
installs prebuilt third-party wheels, some with native implementations.
There is no project C or Rust source and no compiler step in the Python image.
The Go builds and tests use `CGO_ENABLED=0`. Python uses its normal GC
policy. A local Unix stream on a private pod volume replaces shared memory.

## Current request path

1. The [OTel adapter](../client/hindsight/otel.py) converts sampling drops
   to RECORD_ONLY. At 1% head sampling the other 99% still build and encode
   spans so a later trigger can recover them. The client publishes
   through a [Unix socket](abi.md) and drops on exhaustion without waiting for space.
2. The [Go agent](../internal/agent) indexes records and neighbor identities
   by trace ID. Ordinary unselected data stays local until eviction.
3. On selection, agents protect matching records. The [coordinator](../internal/coordinator)
   follows breadcrumbs over existing agent streams. Agents send selected
   spans to the [exporter](../internal/report) for OTLP delivery to the
   Collector and Jaeger.
4. In the demo, [asyncio batching](abi.md) combines adjacent records until
   the next event-loop turn, up to 16 KiB. Triggering flushes pending
   records immediately. This reduces socket calls when a response carries
   a breadcrumb and ends several spans together. It adds a small window
   in which an application crash could lose queued records.

## Socket comparisons

Docker Desktop, 16 closed-loop users, 10 ms inventory lookup, 1% head
sampling and 100% local recording. Each comparison uses five alternating
pairs with 2 s warmup and 8 s measurement per trial. Prometheus and Grafana
remained running. The background traffic container was paused. Values
are medians of trials for each mode. Positive overhead is worse.

| Configuration | Disabled → traced req/s | Disabled → traced p99 (ms) | Throughput loss | p99 change |
| --- | ---: | ---: | ---: | ---: |
| [OTel](../bench/results/07-notes.md) | 1,320 → 1,300 | 18.41 → 19.57 | 1.51% | +6.26% |
| [Direct HTTP](../bench/results/08-notes.md) | 1,328 → 1,314 | 15.43 → 16.66 | 1.06% | +8.03% |
| [OTel, batched](../bench/results/09-notes.md) | 1,298 → 1,298 | 21.80 → 20.06 | −0.01% | −8.00% |
| [OTel, batched, 12 MiB](../bench/results/10-notes.md) | 1,329 → 1,314 | 16.53 → 20.57 | 1.18% | +24.45% |
| [Direct HTTP, batched, 12 MiB](../bench/results/11-compact-direct.jsonl) | 1,337 → 1,321 | 15.78 → 16.04 | 1.16% | +1.65% |

The first three runs used a 128 MiB payload pool per agent. The batched
comparison passed both 5% gates. Its disabled p99 ranged from 17 to 44 ms,
so the apparent speedup is within run-to-run variation. The zero-delay
stress phase still showed a 46.02% capacity loss with batching. Every
recorded span still incurs Python SDK work even when it never reaches Jaeger.

The [first socket quality run](../bench/results/07-quality.json) recovered
all 100 exception traces and a trace selected after 10 seconds. It averaged
852 ns per packed raw event. The 4.809 ms protection p99 ends at the last
agent acknowledgement. It excludes Collector delivery and Jaeger indexing.

The compact [direct recorder](../bench/results/11-notes.md) passed the
primary gates with zero HTTP errors. Its [zero-delay stress run](../bench/results/11-compact-direct-stress.jsonl)
lost 30.86% capacity (7,943 → 5,492 req/s). The compact full processor
lost 45.99% in [the equivalent stress test](../bench/results/10-compact-stress.jsonl).
The [direct quality run](../bench/results/11-quality.json) recovered all
100 exceptions with 6.001 ms p99 protection. These are single-host results.

## Final raw-event change

The compact OTel [quality run](../bench/results/10-quality.json) averaged
1,082 ns per 32-byte event with 2 KiB batches. We increased the raw batch
to 8 KiB, reused the packing layout for equal-width events and bypassed
the loop buffer for immediate flushes when no earlier frame was queued.
The [final SDK quality run](../bench/results/12-quality.json) averaged
862 ns including flush. All 100 exception graphs were complete. Protection
p99 was 1.091 ms. The primary HTTP comparisons above predate this last
change. Their normal requests do not emit raw events.

## What the compact configuration trades away

Both compact runs used 24,576 slots of 512 bytes per agent. This reduces
payload capacity from 128 MiB to 12 MiB. It excludes the trace index,
queues and runtime memory. Smaller slots increase fragmentation for
large spans. The workload still recorded every trace. No transport drops
were observed in either primary run. Buffer size alone did not deliver a
reliable improvement in request latency.

The [retention sweep](../bench/results/10-recall.json) issued manual
selections for five traces per age at 1,280 requests/s and 0% head sampling.
Every probe at 1, 5 and 7 seconds recovered all five spans. No probe at 8,
10 or 12 seconds recovered any spans. Gateway and orders evicted history
after about 7.4 seconds, while inventory retained about 15 seconds. Once
the gateway has evicted the trace and its breadcrumbs, a trigger there
cannot reach the remaining inventory data. These ages vary with load.

For existing OTel applications keep the full processor. For manually
instrumented HTTP handlers, `RECORDER=direct` uses protobuf spans with
Go-side resource enrichment. It carries W3C context, string attributes,
errors and trigger hints. It does not capture arbitrary SDK spans or
implement the full OTel processor API. Its five-pair comparison passed
both targets. The margin is specific to this workload.

## Historical baseline before the socket migration

Pre-socket measurements from the retired C shared-memory writer, slot-sizing
sweeps, encoder profiling, and removed Python GC tuning experiments are
archived in [performance-history.md](performance-history.md).

## Reproduce or review

From the repository root, review saved data without touching Docker.
The summary exits with status 1 when a gate fails or fewer than five
pairs are available, including the three-pair stress comparisons.

```sh
python3 bench/summary.py bench/results/11-compact-direct.jsonl
python3 bench/summary.py bench/results/10-compact.jsonl
python3 bench/summary.py bench/results/09-batch.jsonl
python3 bench/summary.py bench/results/01-otel.jsonl
python3 bench/summary.py bench/results/05-confirm.jsonl
python3 bench/summary.py bench/results/05-confirm-stress.jsonl
```

To measure the current checkout, pause any browser-generated demo traffic
and run these commands individually. The benchmark changes the Compose
head rate and replaces the previous local benchmark output. Run the
restore command even after a missed gate.

```sh
docker compose --profile monitor stop traffic
ROUNDS=5 DURATION=8s STRESS_ROUNDS=3 RECORDER=direct make bench
# Repeat separately with RECORDER=otel for SDK instrumentation.
docker compose exec -T gateway python < bench/profile.py
make quality
python3.12 bench/recall.py
make monitor
```

Use `make demo` instead of `make monitor` to restore only the demo.
