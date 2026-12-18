"""Decompose the raw tracepoint cost in a disposable private pool."""

import json
import os
import struct
import tempfile
import time
import timeit
from pathlib import Path
from statistics import median

from hindsight import Client, Pool
from hindsight.pool import RAW, write

slots = 4096
width = 2048
with tempfile.TemporaryDirectory(dir="/dev/shm") as root:
    path = Path(root) / "pool"
    data = bytearray(4096 + (132 + width) * slots)
    struct.pack_into("<8sII32s", data, 0, b"HIND0001", slots, width, b"a" * 32)
    struct.pack_into(f"<{slots}I", data, 4096, *range(slots))
    path.write_bytes(data)
    pool = Pool(path)
    mapping = pool.mapping()
    tid = b"t" * 16
    payload = b"x" * 32
    client = Client(pool)

    def measure(call):
        ns = []
        for _ in range(9):
            struct.pack_into("<Q", mapping, 64, 0)
            struct.pack_into("<Q", mapping, 128, slots)
            struct.pack_into("<Q", mapping, 192, 0)
            struct.pack_into("<Q", mapping, 256, 0)
            ns.append(timeit.timeit(call, number=slots) * 1e9 / slots)
            client.flush()
        return median(ns)

    with client.trace(tid):
        print(
            json.dumps(
                {
                    "unit": "ns",
                    "getpid": measure(os.getpid),
                    "clock": measure(time.monotonic),
                    "mapping": measure(pool.mapping),
                    "native": measure(lambda: write(mapping, tid, RAW, payload, b"")),
                    "publish": measure(lambda: pool.publish(tid, RAW, payload)),
                    "tracepoint": measure(lambda: client.tracepoint(payload)),
                },
                indent=2,
            )
        )
