"""Verify service load balancing and exact-agent recovery using Jaeger resource tags."""

import concurrent.futures
import contextlib
import json
import subprocess
import sys

from demo import HUB, get, ready, request, validate, wait


def kubectl(*args):
    return subprocess.check_output(
        [
            "kubectl",
            "--kubeconfig=.local/kind-config",
            "--context=kind-hindsight",
            "-n",
            "hindsight",
            *args,
        ],
        text=True,
    )


def run():
    assert wait(ready, 60)["head"] == 0
    workload = json.loads(
        kubectl("get", "pods", "-l", "hindsight=sidecar", "-o", "json")
    )["items"]
    nodes = {
        p["metadata"]["name"]: p["spec"]["nodeName"]
        for p in workload
        if not p["metadata"].get("deletionTimestamp")
    }
    assert len(nodes) == 5 and len(set(nodes.values())) == 2, nodes
    seen = set()
    with concurrent.futures.ThreadPoolExecutor(16) as workers:
        ids = list(workers.map(lambda _: request("error", 35), range(48)))
    assert len(set(ids)) == len(ids)
    for tid in ids:
        with contextlib.redirect_stdout(sys.stderr):
            graph = validate(tid, "exception")
        owners = {}
        for proc in graph["processes"].values():
            tags = {t["key"]: t["value"] for t in proc["tags"]}
            owners[proc["serviceName"]] = tags["k8s.pod.name"]
        assert len(owners) == 3
        assert nodes[owners["gateway"]] != nodes[owners["inventory"]]
        seen.update(owners.values())
    obs = {
        r["trace"]: r for r in get(f"{HUB}/observations") if r["reason"] == "exception"
    }
    assert all(
        obs[tid]["protected"] == 3 and obs[tid]["missed"] == obs[tid]["pending"] == 0
        for tid in ids
    )
    assert seen == set(nodes), (seen, nodes)
    print(
        json.dumps(
            {
                "graphs": len(ids),
                "spans_per_graph": 5,
                "pods": nodes,
                "max_ack_us": max(obs[tid]["micros"] for tid in ids),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    run()
