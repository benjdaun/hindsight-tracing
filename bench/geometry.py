"""Sweep 128 MiB payload pools. Isolate steady eviction age from idle time."""

import json
import os
import subprocess
import sys
import time

from quality import micro, ready, states, wait


def measure(width):
    slots = (128 << 20) // width
    env = dict(os.environ, HEAD_RATE="0", POOL_SLOTS=str(slots), SLOT_BYTES=str(width))
    if states()[0]["Slots"] == slots:
        subprocess.run(
            [
                "docker",
                "compose",
                "up",
                "-d",
                "--force-recreate",
                "--no-deps",
                "gateway-agent",
                "orders-agent",
                "inventory-agent",
            ],
            env=env,
            check=True,
            stdout=sys.stderr,
        )
    subprocess.run(
        ["docker", "compose", "up", "-d"], env=env, check=True, stdout=sys.stderr
    )
    wait(
        lambda: (
            ready() and all(s["Slots"] == slots and s["Connected"] for s in states())
        ),
        60,
    )
    time.sleep(1)
    m = micro()
    # Fill the working set and run long enough to see full-capacity LRU reuse.
    seconds = max(6, int(slots / 1150) + 4)
    run = subprocess.run(
        [
            "docker",
            "compose",
            "run",
            "--rm",
            "-T",
            "load",
            "-mode",
            "on",
            "-duration",
            f"{seconds}s",
            "-warm",
            "1s",
            "-rounds",
            "1",
        ],
        env=env,
        check=True,
        stdout=subprocess.PIPE,
    )
    time.sleep(0.2)
    agents = states()
    assert all(
        s["Dropped"] == 0 and s["Exported"] == 0 and s["Records"] > 0 for s in agents
    )
    return {
        "width": width,
        "slots": slots,
        "cold_ns": m["cold_ns"],
        "warm_ns": m["mean_ns"],
        "load": json.loads(run.stdout),
        "states": agents,
    }


if __name__ == "__main__":
    for kib in map(int, sys.argv[1:] or [32, 16, 8, 4, 2, 1]):
        print(json.dumps(measure(kib * 1024)), flush=True)
