# Iteration 5 · confirmation

Seven pairs with 15 s measurements and 2 s warmups. The SDK adapter cost
0.99% throughput and 6.92% p99 latency. It passed the short test but missed
the longer latency check. CPU saturation remains expensive. Next test a
direct Python Span recorder with resource enrichment in Go. Keep the full
SDK integration for already instrumented services.
