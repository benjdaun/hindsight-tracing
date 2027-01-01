# Documentation

Index of architecture specifications, operational references, benchmarks, and design proposals for Hindsight.

## Implemented Specifications & Guides

| Document | Status | Summary |
| --- | --- | --- |
| [design.md](design.md) | Implemented | Single-cluster architecture, module ownership, data/control paths, acceptance protocol, and deployment constraints. |
| [abi.md](abi.md) | Implemented | Binary Unix-socket framing protocol (`pool.sock`, `pool.id`, 53-byte header, record kinds 1–6, asyncio and raw batching). |
| [opentelemetry.md](opentelemetry.md) | Implemented | Integrating the Python 3.12 SDK with existing OpenTelemetry instrumentation, header propagation, and trigger detectors. |
| [configuration.md](configuration.md) | Reference | Environment variables for the Go agent, coordinator, demo services, and test/benchmark harnesses, plus Compose and kind ports. |
| [performance.md](performance.md) | Current | Measured overhead, recall windows, and reproduction commands for the pure-Python + Unix-socket architecture. |

## Historical Records

| Document | Status | Summary |
| --- | --- | --- |
| [performance-history.md](performance-history.md) | Historical | Archived baseline measurements from the retired C shared-memory writer, slot-sizing sweeps, and removed Python GC tuning experiments. |
| [bench/results/](../bench/results) | Raw Data | Saved JSONL/JSON outputs and notes from iterations `01` through `12` and `kind`. |

## Proposals

| Document | Status | Summary |
| --- | --- | --- |
| [proposals/slo-triggers.md](proposals/slo-triggers.md) | Proposal | Design for loading per-RPC latency thresholds from S3 with background refresh (not yet implemented). |
