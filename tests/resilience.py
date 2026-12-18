"""Opt-in failure injection limited to services in this Compose project."""

import subprocess
import time

from demo import GATEWAY, get, lookup, ready, request, validate, wait


def state(i):
    return get(f"http://127.0.0.1:{19091 + i}/state")


def compose(*args):
    subprocess.run(["docker", "compose", *args], check=True)


def run():
    assert wait(ready, 60)["head"] == 0
    # Committed records are still readable while the Python process is gone.
    tid = request("normal")
    compose("stop", "inventory")
    try:
        assert get(f"{GATEWAY}/collect/{tid}", True)["published"]
        validate(tid, "manual")
    finally:
        compose("start", "inventory")
    wait(lambda: request("normal"))
    # Coordinator outage must not break HTTP. Fresh edges replay on reconnect.
    compose("stop", "coordinator")
    try:
        wait(lambda: all(not state(i)["Connected"] for i in range(3)))
        failed = request("error")
        wait(lambda: lookup(failed))
        assert len(lookup(failed)["spans"]) == 1
    finally:
        compose("start", "coordinator")
    wait(lambda: all(state(i)["Connected"] for i in range(3)))
    validate(failed, "exception")
    # Agent generation changes invalidate old data. New traces attach promptly.
    old = ready()["agent"]
    compose("stop", "gateway-agent")
    try:
        for _ in range(10):
            request("normal", 0)
    finally:
        compose("start", "gateway-agent")
    wait(lambda: ready() and ready()["agent"] != old and state(0)["Connected"])
    validate(request("error"), "exception")
    # Bound retry age when export is impossible. Business requests continue.
    before = state(2)["Failed"]
    compose("stop", "collector")
    try:
        request("error")
        for _ in range(20):
            request("normal", 0)
        wait(lambda: state(2)["Failed"] > before, 8)
    finally:
        compose("start", "collector")
    time.sleep(2)
    validate(request("error"), "exception")
    print(
        "PASS · process exit, coordinator replay, agent replacement and bounded export retry"
    )


if __name__ == "__main__":
    run()
