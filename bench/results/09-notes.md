# Asyncio batching with the full OTel processor

Commit 0e7ef3e. Five pairs of 8-second trials. No HTTP errors or observed
client or agent drops. Both thresholds passed (1,298.02 → 1,298.15 req/s
and 21.80 → 20.06 ms p99). Disabled p99 varied from 17.04 to 43.95 ms.
Treat this as a noisy result. There is no evidence that recording speeds
up requests.

The harness was edited during execution. The shell failed after completing
the ten trials. The primary JSON lines were restored from the original
tee output, and the health snapshots and three-pair zero-delay phase
were run separately against the same containers. Saturation throughput
fell 46.02%. The agents used 65,536 × 2 KiB slots during these trials.
