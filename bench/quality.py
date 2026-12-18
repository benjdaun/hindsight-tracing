"""Measure successful low-level writes, retention under load, and graph coherence."""

import concurrent.futures
import contextlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from demo import GATEWAY, HUB, get, lookup, ready, request, validate, wait


def states():
    return [get(f"http://127.0.0.1:{port}/state") for port in range(19091, 19094)]


def micro():
    # At most half of the 20% free reserve, even during background eviction.
    count = min(1024, states()[0]["Slots"] // 10)

    def once():
        row = get(f"{GATEWAY}/micro?count={count}", True)
        assert row["successes"] == row["count"], row
        time.sleep(0.012)
        return row["mean_ns"]

    cold = once()
    for _ in range(1 + states()[0]["Slots"] // count):
        once()
    samples = [once() for _ in range(20)]
    return {
        "batch": count,
        "cold_ns": cold,
        "samples_ns": samples,
        "mean_ns": statistics.mean(samples),
    }


def graphs(total=100):
    with concurrent.futures.ThreadPoolExecutor(8) as workers:
        ids = list(workers.map(lambda _: request("error"), range(total)))
    assert len(set(ids)) == total

    def observations():
        rows = {
            x["trace"]: x
            for x in get(f"{HUB}/observations")
            if x["reason"] == "exception"
        }
        return (
            [rows[t]["micros"] for t in ids]
            if all(
                t in rows
                and rows[t]["protected"] == 3
                and rows[t]["pending"] == rows[t]["missed"] == 0
                for t in ids
            )
            else None
        )

    samples = sorted(wait(observations))
    with contextlib.redirect_stdout(sys.stderr):
        for tid in ids:
            validate(tid, "exception")
    return {
        "complete": total,
        "expected": total,
        "p99_us": samples[math.ceil(0.99 * total) - 1],
        "samples_us": samples,
    }


def retention():
    # This run also checks for accidental export under a sustained 0% policy.
    cmd = [
        "docker",
        "compose",
        "run",
        "--rm",
        "-T",
        "load",
        "-mode",
        "on",
        "-rounds",
        "1",
        "-warm",
        "0s",
        "-duration",
        "16s",
    ]
    age = float(os.environ.get("RECALL_SECONDS", "5"))
    assert 0 < age <= 12, "select a delay inside the sustained 16s load"
    old = states()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        wait(lambda: states()[0]["Records"] > old[0]["Records"] + 500)
        tid = request("normal")
        start = time.monotonic()
        time.sleep(age)
        assert proc.poll() is None
        assert not lookup(tid)
        before_trigger = states()
        assert all(
            b["Exported"] == a["Exported"]
            for a, b in zip(old, before_trigger, strict=True)
        ), (
            old,
            before_trigger,
        )
        assert get(f"{GATEWAY}/collect/{tid}", True)["published"]
        elapsed = time.monotonic() - start
        output = json.loads(proc.communicate(timeout=30)[0])
        assert proc.returncode == 0
    with contextlib.redirect_stdout(sys.stderr):
        validate(tid, "manual")
    latest = states()
    assert all(
        b["Dropped"] == a["Dropped"] and b["Failed"] == a["Failed"]
        for a, b in zip(old, latest, strict=True)
    )
    return {
        "age_s": elapsed,
        "load": output,
        "evictions": [
            b["Evicted"] - a["Evicted"] for a, b in zip(old, latest, strict=True)
        ],
        "states": latest,
    }


if __name__ == "__main__":
    health = wait(ready, 60)
    assert health["head"] == 0
    wait(lambda: all(r["Connected"] for r in states()))
    result = {}
    for test in sys.argv[1:] or ["micro", "retention", "graphs"]:
        result[test] = {"micro": micro, "retention": retention, "graphs": graphs}[
            test
        ]()
        print(f"completed {test}", file=sys.stderr)
    print(json.dumps(result, indent=2))
    if "micro" in result:
        assert result["micro"]["mean_ns"] < 1000
    if "graphs" in result:
        assert result["graphs"]["p99_us"] < 50000
