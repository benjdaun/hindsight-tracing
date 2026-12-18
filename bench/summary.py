"""Summarize alternating Go HTTP runs. Exit nonzero on a failed gate."""

import json
import sys
from statistics import median


def summarize(rows):
    assert len({(x["Users"], x["DelayMS"]) for x in rows}) == 1
    assert not any(row["Errors"] or not row["Requests"] for row in rows)
    sets = {mode: [v for v in rows if v["Mode"] == mode] for mode in ("off", "on")}
    assert len(sets["on"]) == len(sets["off"]) > 0
    summary = {}
    for mode, data in sets.items():
        summary[mode] = {
            metric: median(v[metric] for v in data)
            for metric in ("RPS", "P50MS", "P95MS", "P99MS")
        }
    loss = 100 * (1 - summary["on"]["RPS"] / summary["off"]["RPS"])
    growth = 100 * (summary["on"]["P99MS"] / summary["off"]["P99MS"] - 1)
    return dict(
        summary,
        pairs=len(sets["on"]),
        throughput_loss_pct=loss,
        p99_growth_pct=growth,
        passed=loss < 5 and growth < 5 and len(sets["on"]) >= 5,
    )


if __name__ == "__main__":
    with open(sys.argv[1]) as stream:
        result = summarize([json.loads(row) for row in stream if row.strip()])
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["passed"] else 1)
