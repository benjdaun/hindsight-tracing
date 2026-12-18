#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export HEAD_RATE=0.01 GC_TUNE=0
docker compose build gateway
docker compose --profile bench up -d
python3.12 - <<'PY'
import sys
sys.path.insert(0,"tests")
from demo import wait,ready
wait(lambda:ready() and ready()["head"]==.01,60)
PY
docker compose run --rm -T load -rounds 1 -duration 10s > bench/results/04-default.jsonl
bench/gc.sh >bench/results/04-default-gc.json
export GC_TUNE=1
bench/compare.sh bench/results/04-tuned
