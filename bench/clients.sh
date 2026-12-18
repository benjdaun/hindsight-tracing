#!/usr/bin/env bash
set -euo pipefail
docker compose exec -T gateway python - <<'PY'
import json
import urllib.request
rows={}
for name in ("gateway","orders","inventory","plain-gateway","plain-orders","plain-inventory"):
    with urllib.request.urlopen(f"http://{name}:8000/healthz") as res:
        app=json.load(res)
        rows[name]={k:app[k] for k in ("failures","unavailable","tracing","recorder")}
print(json.dumps(rows,indent=2))
PY
