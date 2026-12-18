# Compact, batched direct HTTP recorder

The same 38f11fe image used for iteration 10, with RECORDER=direct. Five
pairs, 16 clients, 10 ms lookup, 2 s warmup, 8 s trials, 100% recording
and 1% head sampling. Both primary gates passed. Throughput fell 1.16%
(1,337 to 1,321 requests/s), and p99 grew 1.65% (15.78 to 16.04 ms).
No HTTP errors, reported Python losses or agent drops in the primary run.
The 3-pair zero-delay stress run lost 30.86% capacity (7,943 to 5,492
requests/s). The primary result does not extend to CPU saturation.

At 0% sampling all 12 demo graphs and 100 injected exception graphs were
complete. Protection p99 was 6.001 ms. Five-second recovery succeeded and
raw events averaged 978 ns. The later 8 KiB change only affects raw event
packing and immediate control sends. It was absent from this comparison.
