# Configuration Reference

Environment variables and local ports across the Go sidecar agent, Go coordinator, Python demo services, and verification harnesses.

## Go Sidecar Agent (`cmd/agent`)

| Variable | Default | Range / Values | Description |
| --- | --- | --- | --- |
| `SERVICE_NAME` | `demo` | string | Service name attached to exported OTLP spans. |
| `CLUSTER_ID` | `local` | string | Hashed (SHA-256, first 16 bytes) to form the agent's cluster identity. |
| `POOL_PATH` | `/run/hindsight/pool` | path prefix | Directory/prefix for `pool.sock` and `pool.id`. |
| `POOL_SLOTS` | `24576` | `2` – `1048576` | Number of fixed-size payload slots owned by the agent. |
| `SLOT_BYTES` | `512` | `128` – `1048576` | Byte width of each payload slot (default pool is `24,576 × 512 B = 12 MiB`). |
| `COORDINATOR` | `coordinator:50051` | `host:port` | gRPC address of the coordinator. |
| `OTLP_ADDR` | `collector:4317` | `host:port` | OTLP/gRPC endpoint for exporting selected traces. |
| `REPORT_RATE` | `1000` | `0` – `1000000` | Global reporting rate limit (records/sec). |
| `POLICIES` | `{"head":...,"slow":...,"exception":...}` | JSON map | Per-reason `{weight, local, report}` admission and fair-reporting budgets. |
| `POD_NAME` | *(empty)* | string | Optional `k8s.pod.name` resource attribute on exported spans. |
| `POD_UID` | *(empty)* | string | Optional `service.instance.id` resource attribute on exported spans. |
| `ADMIN_ADDR` | `:9090` | `host:port` | Listen address for `/metrics`, `/healthz`, `/readyz`, and `/state`. |
| `TLS_DIR` | *(empty)* | directory path | Directory containing `ca.crt`, `tls.crt`, and `tls.key` for TLS 1.3 mTLS. |
| `ALLOW_INSECURE` | *(unset)* | `1` | Permit plaintext control-plane gRPC when `TLS_DIR` is unset (isolated local demos only). |

## Go Coordinator (`cmd/coordinator`)

| Variable | Default | Range / Values | Description |
| --- | --- | --- | --- |
| `GRPC_ADDR` | `:50051` | `host:port` | Control-plane gRPC listen address for agent streams. |
| `ADMIN_ADDR` | `:9090` | `host:port` | Listen address for `/metrics`, `/healthz`, `/readyz`, and optional `/observations`. |
| `OBSERVATIONS` | *(unset)* | `1` | Enable the diagnostic `GET /observations` endpoint (demo/debugging only). |
| `TLS_DIR` | *(empty)* | directory path | Directory containing `ca.crt`, `tls.crt`, and `tls.key` for TLS 1.3 mTLS. |
| `ALLOW_INSECURE` | *(unset)* | `1` | Permit plaintext gRPC when `TLS_DIR` is unset (isolated local demos only). |

## Python Demo Services (`demo/app.py`)

| Variable | Default | Range / Values | Description |
| --- | --- | --- | --- |
| `SERVICE_NAME` | *(required)* | `gateway`, `orders`, `inventory` | Role name and OTel `service.name`. |
| `DOWNSTREAM` | *(unset)* | URL | Base URL of the next service hop (`http://orders:8000`, `http://inventory:8000`). |
| `TRACING` | `1` | `0` or `1` | Enable or disable Hindsight tracing (set to `0` for benchmark control services). |
| `RECORDER` | `otel` | `otel` or `direct` | Use the full OpenTelemetry `SpanProcessor` (`otel`) or the lightweight manual HTTP recorder (`direct`). |
| `HEAD_RATE` | `0` | `0.0` – `1.0` | Head-sampling ratio (`0` for the demo; `0.01` during `make bench`). |
| `SLOW_MS` | `150` | integer (ms) | Server span latency threshold that fires a `slow` trigger. |
| `BATCH` | `1` | `0` or `1` | Enable per-event-loop-turn socket batching (`pool.batch_on_loop()`, up to 16 KiB). |
| `POOL_PATH` | `/run/hindsight/pool` | path prefix | Path prefix shared with the local Go sidecar. |

## Tests, Benchmarks, and Makefile

| Variable | Default | Used By | Description |
| --- | --- | --- | --- |
| `GATEWAY` | `http://127.0.0.1:18000` | `tests/*.py` | Gateway HTTP endpoint (overridden to `:28000` by `make kind-*`). |
| `JAEGER` | `http://127.0.0.1:16686` | `tests/*.py` | Jaeger query endpoint (overridden to `:26686` by `make kind-*`). |
| `HUB` | `http://127.0.0.1:19090` | `tests/*.py` | Coordinator admin endpoint (overridden to `:29090` by `make kind-*`). |
| `HINDSIGHT_PYTHON` | `.venv/bin/python` | `internal/pool/pool_test.go` | Python interpreter used by Go cross-language pool tests. |
| `RECALL_SECONDS` | `5` | `bench/quality.py` | Age (in seconds) of the delayed trace-recovery probe. |
| `ROUNDS` | `5` | `bench/compare.sh` | Number of alternating primary benchmark pairs. |
| `DURATION` | `8s` | `bench/compare.sh` | Measurement duration per primary benchmark trial. |
| `STRESS_ROUNDS` | `3` | `bench/compare.sh` | Number of alternating zero-delay stress pairs. |

## Local Ports

All host bindings listen on `127.0.0.1` only.

| Service / Endpoint | Compose | kind |
| --- | ---: | ---: |
| Gateway HTTP (`demo/app.py`) | `18000` | `28000` |
| Jaeger UI & Query API | `16686` | `26686` |
| Coordinator admin (`/observations`, `/metrics`) | `19090` | `29090` |
| Gateway agent admin (`/state`, `/metrics`) | `19091` | — |
| Orders agent admin (`/state`, `/metrics`) | `19092` | — |
| Inventory agent admin (`/state`, `/metrics`) | `19093` | — |
| Prometheus (`make monitor`) | `19095` | — |
| Grafana (`make monitor`) | `13000` | — |
| Flow dashboard (`make flow`) | `19100` | `19100` |
