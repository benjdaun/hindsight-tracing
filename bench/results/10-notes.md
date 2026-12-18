# Compact agent pool, full OTel adapter with asyncio batching

Commit 38f11fe. The pool uses 24,576 × 512 B (12 MiB) per agent. Five
alternating pairs, same load as 09. No HTTP errors. The coverage check
confirmed all three services traced and all three controls were disabled.
The agents counted 128,226, 128,226 and 64,113 span records. No reported
client or agent drops during the primary comparison. Throughput loss was
1.18%, p99 grew 24.45% (16.53 to 20.57 ms), zero-delay capacity fell 45.99%.
Traced p99 was close to the previous 20.06 ms. The control changed by
over 5 ms. Smaller buffers do not establish a latency improvement.

The original 2 KiB raw batch averaged 1,082 ns, missing the 1 µs threshold.
All 100 exception graphs validated. Protection p99 was 5.848 ms.
Five-second manual recovery, all 12 demo graphs and all four outage
scenarios passed. Under a separate 1,280 req/s workload each of the 1, 5
and 7 s cohorts yielded 5/5 complete graphs. All probes at 8, 10 and 12 s
yielded zero spans. Gateway and orders were evicting after 7.4 seconds,
inventory after 15. Expected LRU eviction is distinct from socket drops.
