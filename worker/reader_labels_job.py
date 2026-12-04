"""Re-read a bounded number of labels on original JPEGs with the frozen CPU model."""

import hashlib
import json
import re
import sys
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def run(directory, models, rows):
    import cv2
    import numpy as np
    from cpu_inference import CpuInference
    from reader_speech_worker import PACKAGES
    from reader_visual.job import bounded

    if not 1 <= len(rows) <= 4 or any(version(k) != v for k, v in PACKAGES.items()):
        raise ValueError("Screen observation profile changed")
    cv2.setNumThreads(1)
    engine = CpuInference(models)
    answers = []
    try:
        for row in rows:
            digest = row["frame_sha256"]
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Invalid original screen frame identifier")
            data = bounded(directory / f"{digest}.jpg", 8 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Original screen image changed")
            bgr = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
            if bgr is None or bgr.shape[0] * bgr.shape[1] > 1920 * 1080:
                raise ValueError("Invalid screen dimensions")
            enlarged = cv2.resize(bgr, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            answers.append(engine.recognize_image(enlarged))
    finally:
        engine.release()
    return answers


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(sys.argv) != 3 or len(raw) > 4096:
            raise ValueError("Invalid source screen request")
        result = run(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(raw))
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, TypeError, ValueError, KeyError, RuntimeError):
        print("Could not validate local screen observations", file=sys.stderr)
        sys.exit(1)
