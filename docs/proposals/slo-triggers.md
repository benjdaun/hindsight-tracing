# Per-RPC latency triggers from S3 (proposal)

Each Python worker loads its service's thresholds once and refreshes them
in the background. The Go agent and coordinator already handle `slow`.
For an SLO of 99% of calls within 80 ms, collect each call over 80 ms.
Evaluate the 99% objective separately using request metrics.

```yaml
orders:
  default_ms: 150
  endpoints_ms:
    "orders.v1.Orders/Create": 80
    "GET /orders/{id}": 40
inventory:
  default_ms: 60
```

Use a stable SERVER span name shared by instrumentation and YAML. The demo
currently names server spans by service, so set the name in both recorder
paths to the RPC method or HTTP method plus route template. Avoid raw URLs.

## Load outside the request path

Use boto3 and PyYAML in the application with a workload role granted
`s3:GetObject` on this object. Create the S3 client once per worker.

```python
import os
import boto3
import yaml
from contextlib import closing

service = os.environ["SERVICE_NAME"]
s3 = boto3.client("s3")
limits = (150_000_000, {})  # cold-start fallback in ns

def ns(ms):
    if type(ms) is not int or ms <= 0:
        raise ValueError("expected positive whole milliseconds")
    return ms * 1_000_000

def refresh():
    global limits
    obj = s3.get_object(Bucket="example-config", Key="tracing/slos.yaml")
    with closing(obj["Body"]) as body:
        cfg = yaml.safe_load(body.read())[service]
    routes = {k: ns(v) for k, v in cfg.get("endpoints_ms", {}).items()}
    limits = ns(cfg["default_ms"]), routes

def too_slow(name, elapsed_ns):
    default, routes = limits
    return elapsed_ns > routes.get(name, default)
```

Run `await asyncio.to_thread(refresh)` at startup and every minute with
jitter in a lifespan task. Catch and log failures on each attempt, retain
the last good snapshot and retry. Track snapshot age. Never mutate a
published dictionary. A span uses the configuration active at completion.

## Replace the fixed slow branch after exception handling

In [HindsightSpanProcessor.on_end](../../client/hindsight/otel.py), import
`SpanKind` from `opentelemetry.trace` and inject the predicate as
`self.too_slow`. Keep AWS dependencies out of the tracing library.

```python
elif span.kind == SpanKind.SERVER and self.too_slow(
    span.name, span.end_time - span.start_time
):
    self.client.trigger("slow", tid)
```

In [HTTPSpan.__exit__](../../client/hindsight/direct.py), inject the same
predicate on the recorder.

```python
elif pb.kind == Span.SPAN_KIND_SERVER and self.recorder.too_slow(
    pb.name, pb.end_time_unix_nano - self.start
):
    client.trigger("slow", self.trace_id)
```

This policy excludes outbound CLIENT spans. Give them separate budgets
if caller latency matters. A slow call can still lose early spans if its
duration exceeds local retention.
