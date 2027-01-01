SHELL := /bin/bash
PYTHON ?= python3.12
VENV := $(CURDIR)/.venv/bin
export PYTHONPATH := $(CURDIR)/client
export HINDSIGHT_PYTHON := $(VENV)/python
.PHONY: help demo build up check explore flow down install test lint proto bench quality resilience

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# Build before starting services that share the same two local image tags.
demo: up ## Build, start Compose at 0% head sampling, and verify demo traces
	$(PYTHON) tests/demo.py

build: ## Build Go control and Python demo Docker images
	docker compose build coordinator gateway

up: build ## Start Compose stack at 0% head sampling
	HEAD_RATE=0 docker compose up -d

check: ## Rerun black-box demo assertions against Compose
	$(PYTHON) tests/demo.py

explore: ## Launch interactive terminal demo against Compose
	$(PYTHON) tests/explore.py

flow: ## Serve local flow dashboard UI on :19100
	$(PYTHON) demo/flow/server.py

down: ## Stop and remove Compose stack and volumes
	docker compose --profile bench --profile monitor down -v

install: ## Create .venv (Python 3.12) and install client and dev tools
	uv venv --allow-existing --python 3.12 .venv
	uv pip install --only-binary :all: -e ./client -r demo/requirements.txt pytest ruff grpcio-tools

test: ## Run Python unit tests and Go tests (CGO_ENABLED=0)
	$(VENV)/python -m pytest -q client
	CGO_ENABLED=0 go test -count=1 ./...

lint: ## Run go vet and ruff lint/format checks
	go vet ./...
	$(VENV)/ruff check client demo bench tests
	$(VENV)/ruff format --check client demo bench tests

proto: ## Regenerate Go protobuf and gRPC stubs from control/v1/control.proto
	GOBIN=$(CURDIR)/.local/bin go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.8
	GOBIN=$(CURDIR)/.local/bin go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.5.1
	PATH="$(CURDIR)/.local/bin:$$PATH" $(VENV)/python -m grpc_tools.protoc -I . --go_out=. --go_opt=paths=source_relative --go-grpc_out=. --go-grpc_opt=paths=source_relative control/v1/control.proto

bench: build ## Run Compose paired latency/throughput benchmark (.local/benchmark*)
	bench/compare.sh .local/benchmark

quality: up ## Check control latency, 100 complete graphs, and recall under load
	$(PYTHON) bench/quality.py

resilience: up ## Run fault-injection resilience tests against Compose
	$(PYTHON) tests/resilience.py

KIND_ENV := GATEWAY=http://127.0.0.1:28000 JAEGER=http://127.0.0.1:26686 HUB=http://127.0.0.1:29090
.PHONY: kind-up kind-demo kind-check kind-explore kind-status kind-down

kind-up: build ## Create or update isolated 2-node kind cluster
	deploy/kind/manage.sh up

kind-demo: kind-up ## Start kind cluster and run full demo + replica checks
	$(MAKE) kind-check

kind-check: ## Run demo and replica assertions against kind
	$(KIND_ENV) $(PYTHON) tests/demo.py
	$(KIND_ENV) $(PYTHON) tests/replicas.py

kind-explore: ## Launch interactive terminal demo against kind
	$(KIND_ENV) $(PYTHON) tests/explore.py

kind-status: ## Show kind cluster status
	deploy/kind/manage.sh status

kind-down: ## Delete the isolated kind cluster
	deploy/kind/manage.sh down

.PHONY: monitor
monitor: up ## Start Compose demo with Prometheus, Grafana, and traffic generator
	docker compose --profile monitor up -d prometheus grafana traffic
