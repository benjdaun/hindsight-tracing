"""Reject fast runs where the workload silently bypassed recording."""

import json
import sys
from pathlib import Path


def verify(prefix):
    def read(suffix):
        return json.loads(Path(prefix + suffix).read_text())

    clients = read("-clients.json")
    before = read("-before.json")
    after = read("-states.json")
    trials = Path(prefix + ".jsonl").read_text().splitlines()
    requests = sum(
        row["Requests"] for row in map(json.loads, trials) if row["Mode"] == "on"
    )
    # Warmups contribute additional records, so measured requests are a lower bound.
    for role, initial, final, spans in zip(
        ("gateway", "orders", "inventory"), before, after, (2, 2, 1), strict=True
    ):
        client = clients[role]
        assert client["tracing"] and not clients["plain-" + role]["tracing"], role
        assert client["failures"] == client["unavailable"] == 0, (role, client)
        assert final["Connected"] and final["Dropped"] == initial["Dropped"], role
        assert final["Records"] - initial["Records"] >= requests * spans, role


if __name__ == "__main__":
    verify(sys.argv[1])
