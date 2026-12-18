SHELL := /bin/bash
PYTHON ?= python3.12
VENV := $(CURDIR)/.venv/bin
export PYTHONPATH := $(CURDIR)/client
export HINDSIGHT_PYTHON := $(VENV)/python
.PHONY: demo build up check explore flow down install test lint proto bench quality resilience

# Build before starting services that share the same two local image tags.
demo: up
	$(PYTHON) tests/demo.py

build:
	docker compose build coordinator gateway

up: build
	HEAD_RATE=0 docker compose up -d

check:
	$(PYTHON) tests/demo.py

explore:
	$(PYTHON) tests/explore.py

flow:
	$(PYTHON) demo/flow/server.py

down:
	docker compose --profile bench --profile monitor down -v

install:
	uv venv --allow-existing --python 3.12 .venv
	uv pip install --only-binary :all: -e ./client -r demo/requirements.txt pytest ruff grpcio-tools

test:
	$(VENV)/python -m pytest -q client
	CGO_ENABLED=0 go test -count=1 ./...

lint:
	go vet ./...
	$(VENV)/ruff check client demo bench tests
	$(VENV)/ruff format --check client demo bench tests

proto:
	GOBIN=$(CURDIR)/.local/bin go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.8
	GOBIN=$(CURDIR)/.local/bin go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.5.1
	PATH="$(CURDIR)/.local/bin:$$PATH" $(VENV)/python -m grpc_tools.protoc -I . --go_out=. --go_opt=paths=source_relative --go-grpc_out=. --go-grpc_opt=paths=source_relative control/v1/control.proto

bench: build
	bench/compare.sh .local/benchmark

quality: up
	$(PYTHON) bench/quality.py

resilience: up
	$(PYTHON) tests/resilience.py

KIND_ENV := GATEWAY=http://127.0.0.1:28000 JAEGER=http://127.0.0.1:26686 HUB=http://127.0.0.1:29090
.PHONY: kind-up kind-demo kind-check kind-explore kind-status kind-down

kind-up: build
	deploy/kind/manage.sh up

kind-demo: kind-up
	$(MAKE) kind-check

kind-check:
	$(KIND_ENV) $(PYTHON) tests/demo.py
	$(KIND_ENV) $(PYTHON) tests/replicas.py

kind-explore:
	$(KIND_ENV) $(PYTHON) tests/explore.py

kind-status:
	deploy/kind/manage.sh status

kind-down:
	deploy/kind/manage.sh down

.PHONY: monitor
monitor: up
	docker compose --profile monitor up -d prometheus grafana traffic
