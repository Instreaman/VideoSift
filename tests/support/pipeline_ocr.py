"""Deterministic frame backend. Model gates belong to the isolated test directory."""

import json
import sys
import time
from pathlib import Path

root, image, mode = sys.argv[1:]
pixels = Path(image).read_bytes()
assert len(pixels) == 320 * 180 * 3
assert max(pixels) > 200 and min(pixels) < 50
if (Path(root) / "hold").exists():
    (Path(root) / "entered").touch()
    deadline = time.monotonic() + 45
    while not (Path(root) / "release").exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("Test gate timed out")
        time.sleep(0.02)
observations = ["术语：CPU=Central processing unit"]
if mode == "deep":
    observations.append("公式：f=1/T")
sys.stdout.buffer.write(json.dumps(observations).encode("utf-8"))
