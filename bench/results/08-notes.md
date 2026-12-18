# Direct HTTP recorder on the same socket transport

Same five pairs, workload, Python defaults and buffer sizes as iteration 07.
The direct recorder lost 1.06% throughput and added 8.03% p99 latency.
All primary HTTP requests succeeded. The Python workers reported no failures
or unavailable sends. Keep the full OTel adapter as the default.

The separate stress comparison was confounded by the next build overlapping
part of its disabled runs (4,369 to 8,703 req/s). Do not use its relative
throughput for capacity planning. Agent counters are cumulative across runs
when Compose reuses an agent.
