# AGENTS.md

Instructions for coding agents working in `hindsight-tracing`.

## Overview

Hindsight is a retroactive distributed tracing system with a Python 3.12 client SDK, Go sidecar agents, and a Go coordinator:

- `client/hindsight/`: Pure-Python SDK (`Client`, `Pool`, OTel adapter, direct HTTP recorder, sliding-window trigger detectors).
- `client/tests/`: Python unit tests (`pytest`).
- `internal/pool/`: Go Unix-socket stream receiver, slot allocation, and recycling.
- `internal/agent/`: Trace index, whole-trace LRU eviction, trigger admission, priority, and weighted reporting.
- `internal/coordinator/`: Connected agent registry, breadcrumb graph traversal, and retry logic.
- `internal/report/`: Lazy OTLP/gRPC export to the Collector and Jaeger.
- `internal/runtimecfg/`: Shared Go process config, TLS credentials, and admin HTTP server (`/metrics`, `/healthz`, `/readyz`).
- `control/v1/`: Protobuf definitions and generated Go gRPC stubs.
- `cmd/{agent,coordinator,load}/`: Go entry points and closed-loop load generator.
- `demo/`: FastAPI checkout demo (`gateway -> orders -> inventory`), synthetic traffic generator, and flow UI (`demo/flow/`).
- `deploy/`: Dockerfiles, OTel Collector config, Prometheus/Grafana provisioning, and isolated `kind` cluster manifests.
- `tests/`: Stdlib-only black-box acceptance tests (`demo.py`, `replicas.py`, `resilience.py`) and interactive CLI (`explore.py`).
- `bench/`: Benchmark harnesses, profilers, and saved raw measurements in `bench/results/`.
- `docs/`: Architecture specs, ABI, OTel guide, configuration reference, performance notes, and proposals (`docs/proposals/`).

## Build, Test, and Lint

Use the `Makefile` targets from the repository root:

```sh
make install   # Create .venv (Python 3.12 via uv) and install client + dev tools
make test      # Run Python unit tests (pytest client) and Go tests (CGO_ENABLED=0 go test -count=1 ./...)
make lint      # Run go vet, ruff check, and ruff format --check
make proto     # Regenerate Go protobuf/gRPC files from control/v1/control.proto
```

Docker / Kubernetes verification (requires Docker Desktop / kind):

```sh
make demo        # Build images, start Compose at HEAD_RATE=0, run tests/demo.py
make check       # Rerun tests/demo.py against running Compose stack
make resilience  # Fault-injection tests (stops/restarts services)
make quality     # Control latency, 100 complete graphs, and recall under load
make kind-demo   # Build and verify isolated 2-node kind cluster (.local/kind-config)
make down        # Tear down Compose stack and volumes
make kind-down   # Tear down kind cluster
```

## Hard Constraints

- **Pure-Python wheel:** `client/` builds as `py3-none-any` with Python `>=3.12,<3.13`. Do not add C/Rust extensions or require a compiler in `deploy/Python.Dockerfile`.
- **No CGO:** Go binaries and tests must build and pass with `CGO_ENABLED=0` (Go 1.26).
- **No SDK GC tuning:** Leave Python garbage collection policy untouched in `client/hindsight/`.
- **Formatting & linting:** Python code must pass `ruff check` and `ruff format --check` per `ruff.toml` (`target-version = "py312"`, `line-length = 88`, rules `E4, E7, E9, F, I, B`). Go code must pass `go vet ./...` and `gofmt`.
- **Nonblocking data path:** Python workers must drop records on socket backpressure rather than blocking request handlers.

## Cross-Language Invariants

- **Local Unix-socket ABI (`docs/abi.md`):** Any change to the 53-byte frame header, little-endian integer layout, or record kinds (`1` raw, `2` OTLP, `3` breadcrumb, `4` trigger, `5` packed, `6` direct) must be updated together in `client/hindsight/pool.py`, `internal/pool/pool.go`, and `docs/abi.md`.
- **Protobuf schema:** After editing `control/v1/control.proto`, run `make proto` and commit the regenerated `control.pb.go` and `control_grpc.pb.go`.
- **Encoding parity:** Fast-path OTLP serialization in `client/hindsight/encoding.py` must remain byte-compatible with the OpenTelemetry SDK encoder; verify with `client/tests/test_encoding.py`.
- **Security boundary:** `hindsight-*` headers are trusted only on internal hops and must be stripped at public ingress/egress. `ALLOW_INSECURE=1` is strictly for isolated local Compose demos; `kind` uses mTLS via `TLS_DIR`.

## Testing and Benchmark Hygiene

- Unit tests (`make test`) do not require Docker and should always be run after code changes.
- `tests/` contains black-box integration scripts that expect a running Compose or kind stack—do not run bare `pytest` at the repo root expecting those to execute as unit tests.
- Before running `make bench`, pause background traffic (`docker compose --profile monitor stop traffic`). After `make bench`, restore the 0% head-sampling demo policy with `make demo`.
- Do not delete or rewrite historical raw measurements in `bench/results/`; add new numbered runs when recording new benchmark iterations.

## Documentation Conventions

- Keep implemented specifications in `docs/` (`design.md`, `abi.md`, `opentelemetry.md`, `configuration.md`, `performance.md`) and unimplemented design proposals in `docs/proposals/` (for example, `docs/proposals/slo-triggers.md`).
- Update `docs/configuration.md` when adding or changing environment variables or default ports.
- Update `docs/README.md` when adding, moving, or retiring documentation files.
