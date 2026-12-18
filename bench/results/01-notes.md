# Iteration 1 · stock OTel span encoding

App 52e11d8, driver ce0e34c, Docker Desktop Linux arm64, 10 vCPUs and
7.75 GiB. One FastAPI worker per service. 4,096 × 32 KiB per sidecar.
No HTTP errors in the ten primary trials. Median throughput fell 2.14%
(1,299 → 1,272 req/s). Median p99 increased 8.70% (18.73 → 20.36 ms).
The 5% p99 gate failed. At steady load the gateway and orders were
evicting after roughly 1.3 seconds. The zero-delay stress run fell from
7,749 to 4,050 req/s. One isolated profile inside the gateway measured
8.59 µs/span for SDK construction and 33.07 µs/span including the processor,
with a fake publisher. Encoding the same resource each time dominates.
Next, sweep slot sizes and reuse immutable resource/scope encodings.
