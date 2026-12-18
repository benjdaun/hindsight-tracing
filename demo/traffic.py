"""Steady demo traffic with occasional sampled and anomalous requests."""

import itertools
import time
import urllib.request

for scenario in itertools.cycle(
    ["normal"] * 8 + ["head", "error"] + ["normal"] * 9 + ["slow"]
):
    try:
        with urllib.request.urlopen(
            f"http://gateway:8000/demo/{scenario}", timeout=4
        ) as response:
            response.read()
    except OSError as error:
        print(error, flush=True)
    time.sleep(0.5)
