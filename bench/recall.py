"""Measure the fraction of complete traces still recoverable by age in Compose."""

import json
import subprocess
import time

from quality import GATEWAY, get, lookup, ready, request, states, wait


def run():
    assert wait(ready, 60)["head"] == 0
    old = states()
    probes = {}
    ages = (1, 5, 7, 8, 10, 12)
    with subprocess.Popen(
        [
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
        ],
        stdout=subprocess.PIPE,
    ) as load:
        wait(lambda: states()[0]["Records"] > old[0]["Records"] + 500)
        for age in ages:
            probes[age] = []
            for _ in range(5):
                tid = request("normal")
                probes[age].append((tid, time.monotonic()))
        actual = {}
        for age, group in probes.items():
            actual[age] = []
            for tid, started in group:
                time.sleep(max(0, started + age - time.monotonic()))
                assert load.poll() is None
                assert get(f"{GATEWAY}/collect/{tid}", True)["published"]
                actual[age].append(round(time.monotonic() - started, 3))
        output = json.loads(load.communicate(timeout=25)[0])
        assert load.returncode == 0 and not output["Errors"]
    # All triggers have had at least two seconds to pass through Jaeger.
    reports = []
    for age, group in probes.items():
        counts = [len((lookup(tid) or {}).get("spans", [])) for tid, _ in group]
        reports.append(
            dict(
                target_s=age,
                observed_s=actual[age],
                spans=counts,
                complete=counts.count(5),
            )
        )
    latest = states()
    return dict(
        load=output,
        probes=reports,
        agents=[
            {
                "last_eviction_age_s": b["LastEvictionSeconds"],
                "evictions": b["Evicted"] - a["Evicted"],
                "dropped": b["Dropped"] - a["Dropped"],
                "failed": b["Failed"] - a["Failed"],
            }
            for a, b in zip(old, latest, strict=True)
        ],
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
