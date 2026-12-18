#!/usr/bin/env bash
# Collect all samples even when a comparison fails a gate.
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:?provide a fresh output prefix, e.g. .local/run}
mkdir -p "$(dirname "$out")"
export HEAD_RATE=0.01
docker compose --profile bench up -d
python3.12 - <<'PY' > "$out-before.json"
import sys,json
sys.path.insert(0,"bench")
from quality import wait, ready, states
wait(lambda: ready() and ready()["head"] == 0.01 and all(s["Connected"] for s in states()),60)
print(json.dumps(states(),indent=2))
PY
docker compose run --rm -T load -rounds "${ROUNDS:-5}" -duration "${DURATION:-8s}" | tee "$out.jsonl"
python3.12 - <<'PY' > "$out-states.json"
import sys,json
sys.path.insert(0,"bench")
from quality import states
print(json.dumps(states(),indent=2))
PY
bench/clients.sh > "$out-clients.json"
docker compose run --rm -T load -delay 0 -rounds "${STRESS_ROUNDS:-3}" -duration 5s | tee "$out-stress.jsonl"
python3.12 bench/coverage.py "$out"
python3.12 bench/summary.py "$out.jsonl"
