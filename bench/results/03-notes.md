# Iteration 3 · packed events, cached OTLP envelope, 2 KiB slots

Same run lengths as iteration 1. Processor-inclusive span creation fell
from 33.07 to 11.88 µs in the isolated container profile. Actual app raw
event writes averaged 457 ns over 20 batches of 1,024 successful events.
A full five-span trace was recovered after 10.008 seconds under load.
All 100 exception traces validated, p99 local admission to last agent
acknowledgement 1.908 ms. No pool drops or HTTP errors.

The paired throughput loss was 2.64%. Median p99 increased 31.70%
(16.08 → 21.18 ms). This fails the latency gate despite the faster
processor. Next, instrument Python collection pauses in both modes.
