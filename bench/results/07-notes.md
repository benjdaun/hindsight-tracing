# Unix socket with the full OpenTelemetry processor

Commit 5b74692. Docker Desktop on arm64, Python 3.12 defaults, no application
GC hooks or tuning. The Python build produced a py3-none-any wheel. Both
variants ran the FastAPI demo with 16 users and the same 10 ms lookup.
Grafana and Prometheus remained up. The synthetic traffic container was stopped.
Local build and unit checks overlapped part of the first comparison.

Five alternating pairs (8 s per trial after 2 s warmup), 1% head sampling.
Median throughput fell 1.51% (1,320 → 1,300 req/s), p99 grew 6.26%
(18.41 → 19.57 ms). The latency gate failed. No HTTP errors, client losses
or agent drops in the primary comparison. The sidecars counted 129,362,
129,362 and 64,681 span records respectively. The separate zero-delay
three-pair comparison lost 51.21% throughput.

At 0% head sampling the raw-event average was 852 ns, including final
flush. All 100 exception traces validated in Jaeger. Protection p99 was
4.809 ms. A full trace was recovered 10.011 s after its request.
