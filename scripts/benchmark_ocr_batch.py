"""Measure the actual isolated OCR helper on the same four decoded boards."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def measure(worker, models, mode, paths, batched):
    command = [sys.executable, "-I", worker / "pipeline_ocr.py"]
    start = time.perf_counter()
    if batched:
        raw = subprocess.check_output([*command, "--batch", models, mode, *paths], timeout=240)
        rows = [json.loads(line) for line in raw.splitlines()]
        if [r[0] for r in rows] != list(range(len(paths))):
            raise ValueError("Frame order changed")
        result = [r[1] for r in rows]
    else:
        result = [
            json.loads(subprocess.check_output([*command, models, path, mode], timeout=60))
            for path in paths
        ]
    return result, time.perf_counter() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("video", "ffmpeg", "models", "baseline-worker", "worker-dir", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    raw = subprocess.check_output(
        [
            args.ffmpeg,
            "-v",
            "error",
            "-i",
            args.video,
            "-vf",
            "fps=1",
            "-an",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-frames:v",
            "4",
            "pipe:1",
        ],
        timeout=30,
    )
    size = 320 * 180 * 3
    if len(raw) != 4 * size:
        raise ValueError("Expected the fixed four-board clip")
    report = {"rgb_sha256": hashlib.sha256(raw).hexdigest(), "runs": {}}
    with tempfile.TemporaryDirectory() as directory:
        paths = [Path(directory) / f"{i}.rgb" for i in range(4)]
        for i, path in enumerate(paths):
            path.write_bytes(raw[i * size : (i + 1) * size])
        for mode in ("standard", "deep"):
            runs = {"baseline": [], "batch": []}
            reference = None
            for i in range(3):
                for batch in (False, True) if i % 2 == 0 else (True, False):
                    worker = args.worker_dir if batch else args.baseline_worker
                    output, elapsed = measure(worker, args.models, mode, paths, batch)
                    if reference is None:
                        reference = output
                    if output != reference:
                        raise ValueError("OCR output changed")
                    runs["batch" if batch else "baseline"].append(elapsed)
            print(mode, runs, flush=True)
            report["runs"][mode] = runs | {"text": reference}
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
