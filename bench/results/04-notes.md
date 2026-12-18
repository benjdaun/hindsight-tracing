# Iteration 4 · CPython 3.12 heap policy

With default collection thresholds the 10 s diagnostic pair plus warmups
saw 27 generation-2 collections across the traced apps and 20 across
the controls. The maximum traced generation-2 pause was 13.71 ms.

The demo calls gc.collect and gc.freeze once after imports and sets
thresholds to (10000, 10, 10) for both traced and disabled variants.
Garbage collection stays enabled. This is an application setting, never
applied by the SDK. All six workers recorded zero collections in the
primary comparison. Memory use and pause distribution should be checked
again under different allocation patterns. Use GC_TUNE=0 to opt out.

The five-pair comparison passed at 1,296.6 vs 1,293.4 req/s and p99
14.78 vs 16.25 ms. The observed improvement fits host variance. Do not
infer that tracing makes the app faster. Retain a longer confirmation run.

The tuned quality rerun averaged 545 ns/raw write, 100/100 complete
exception graphs, 1.357 ms p99 acknowledgement and successful recall at
10.012 s. Stopping the app left its committed spans available. Stopping
the coordinator showed exactly one local span before replay and all five
after reconnect. A stopped agent did not block successful HTTP requests.
A stopped Collector caused bounded export failure and subsequent requests
traced normally after recovery.

The separate three-pair no-delay stress test reached 4,941 traced vs 8,404
untraced req/s (41.21% lower capacity). GC tuning does not remove the CPU
cost of generating full Python SDK spans. Recheck peak capacity before
deploying this adapter in a CPU-bound application.
