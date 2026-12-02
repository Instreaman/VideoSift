"""Start the isolated Worker using the connection owner's monotonic deadline."""

import os
import re
import runpy
import sys
import time
from pathlib import Path
from threading import Timer


def main() -> int:
    mock = sys.argv[2:] == ["--mock-transcribe"]
    cpu = len(sys.argv) == 6 and sys.argv[2] == "--cpu-transcribe"
    if len(sys.argv) != 2 and not mock and not cpu:
        return 2
    now = time.monotonic_ns()
    arg = sys.argv[1]
    if arg == "--supervised":
        remaining = 5_000_000_000  # The Rust owner enforces the earlier connection deadline.
    elif arg.isascii() and arg.isdigit() and len(arg) <= 20:
        remaining = int(arg) - now
    else:
        return 2
    if not 0 < remaining <= 5_000_000_000:
        return 2
    timer = Timer(remaining / 1e9, os._exit, args=(2,))
    timer.start()
    try:
        entry = Path(__file__)
        protocol = runpy.run_path(str(entry.with_name("protocol.py")))
        backend = None
        if cpu:
            model_root, artifact_root = (Path(path) for path in sys.argv[3:5])
            video_id = sys.argv[5]
            if not (
                model_root.is_absolute()
                and artifact_root.is_absolute()
                and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", video_id)
            ):
                return 2
            inference = runpy.run_path(str(entry.with_name("cpu_inference.py")))
            backend = inference["make_transcriber"](model_root, artifact_root, video_id)
        return protocol["serve"](timer, mock, backend)
    except OSError:
        return 2
    finally:
        timer.cancel()


if __name__ == "__main__":
    sys.exit(main())
