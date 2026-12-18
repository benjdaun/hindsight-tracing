"""Black-box acceptance tests. Uses only Python standard library."""

import json
import os
import time
import urllib.error
import urllib.request

GATEWAY = os.getenv("GATEWAY", "http://127.0.0.1:18000")
JAEGER = os.getenv("JAEGER", "http://127.0.0.1:16686")
HUB = os.getenv("HUB", "http://127.0.0.1:19090")


def get(url, post=False):
    req = urllib.request.Request(url, method="POST" if post else "GET")
    with urllib.request.urlopen(req, timeout=6) as resp:
        return json.load(resp)


def wait(fn, timeout=15):
    end = time.monotonic() + timeout
    last = None
    while True:
        try:
            last = fn()
            if last:
                return last
        except (OSError, ValueError) as exc:
            last = exc
        if time.monotonic() > end:
            raise TimeoutError(f"{fn}: {last}")
        time.sleep(0.1)


def request(scenario, delay=10):
    body = get(f"{GATEWAY}/demo/{scenario}?delay={delay}")
    assert body["result"] == {
        "error": "fallback",
        "fanout": ["available", "available"],
    }.get(scenario, "available")
    assert int(body["trace_id"], 16)
    return body["trace_id"]


def lookup(tid):
    try:
        traces = get(f"{JAEGER}/api/traces/{tid}")["data"]
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return
        raise
    return traces[0] if traces else None


def complete(tid, count=5):
    def check():
        graph = lookup(tid)
        if graph and len(graph["spans"]) >= count:
            return graph

    return wait(check, timeout=60)


def validate(tid, reason, count=5, primary=None):
    graph = complete(tid, count)
    spans = graph["spans"]
    by_id = {s["spanID"]: s for s in spans}
    assert len(spans) == len(by_id) == count, (tid, len(spans))
    roles = {p["serviceName"] for p in graph["processes"].values()}
    assert roles == {"gateway", "orders", "inventory"}, roles
    expected = {
        "gateway": None,
        "orders": "call dependency",
        "inventory": "call dependency",
        "hindsight.tracepoint": "inventory",
    }
    roots = 0
    for span in spans:
        assert span["traceID"] == tid
        tags = {tag["key"]: tag["value"] for tag in span["tags"]}
        assert tags["hindsight.trigger.reason"] == reason, (tags, tid)
        assert tags["hindsight.trigger.primary"] == (primary or tid)
        name = span["operationName"]
        role = graph["processes"][span["processID"]]["serviceName"]
        if name == "gateway":
            roots += 1
            assert not span["references"] or reason == "head"
            continue
        parent = by_id[span["references"][0]["spanID"]]
        want = role if name == "call dependency" else expected[name]
        assert parent["operationName"] == want, (span, parent)
        if name in ("orders", "inventory"):
            upstream = graph["processes"][parent["processID"]]["serviceName"]
            assert upstream == {"orders": "gateway", "inventory": "orders"}[name]
    assert roots == 1
    print(f"{reason:10} {count} spans  {JAEGER}/trace/{tid}", flush=True)
    return graph


def ready():
    health = get(f"{GATEWAY}/healthz")
    if not health["agent"] or not health["tracing"]:
        return False
    get(f"{JAEGER}/api/services")
    get(f"{HUB}/observations")
    return health


def run():
    health = wait(ready, 60)
    assert health["head"] == 0, "use HEAD_RATE=0 for deterministic demo"
    normal = wait(lambda: request("normal"), 30)
    failed = request("error")
    error = validate(failed, "exception")
    assert any(s["logs"] for s in error["spans"]), "missing exception"
    obs = wait(
        lambda: next(
            (
                x
                for x in get(f"{HUB}/observations")
                if x["trace"] == failed and x["protected"] >= 3
            ),
            None,
        )
    )
    assert obs["missed"] == obs["pending"] == 0
    assert lookup(normal) is None
    print("ordinary   no export at 0% head sampling")
    for scenario, reason, n in [
        ("after", "after", 5),
        ("manual", "manual", 5),
        ("head", "head", 5),
        ("fanout", "fanout", 9),
        ("raw", "raw", 6),
        ("slow", "slow", 5),
    ]:
        validate(request(scenario), reason, n)
    prior = [request("remember") for _ in range(3)]
    main = request("queue")
    validate(main, "queue")
    for tid in prior:
        validate(tid, "queue", primary=main)
    assert lookup(normal) is None
    assert get(f"{GATEWAY}/collect/{normal}", True)["published"]
    validate(normal, "manual")
    assert get(f"{GATEWAY}/healthz")["failures"] == 0
    print("PASS · 12 complete graphs including retroactive manual collection")


if __name__ == "__main__":
    run()
