"""Read one source-bound RGB frame in an isolated CPU process."""

import json
import runpy
import sys
from pathlib import Path


def main(models, file, mode):
    import numpy as np

    if mode not in {"standard", "deep"} or file.stat().st_size != 320 * 180 * 3:
        raise ValueError("Invalid frame")
    image = np.fromfile(file, dtype=np.uint8).reshape(180, 320, 3)[:, :, ::-1].copy()
    engine = runpy.run_path(str(Path(__file__).with_name("cpu_inference.py")))["CpuInference"](
        models
    )
    lines = list(engine.recognize_image(image))
    if mode == "deep":
        # Keep complete lines in view during the higher-scale pass.
        enlarged = np.repeat(np.repeat(image, 2, axis=0), 2, axis=1)
        lines.extend(engine.recognize_image(enlarged))
    selected = list(dict.fromkeys(text.strip() for text in lines if text.strip()))
    payload = json.dumps(selected, ensure_ascii=False).encode("utf-8")
    if len(selected) > 32 or len(payload) > 16384:
        raise ValueError("Frame evidence exceeds budget")
    sys.stdout.buffer.write(payload)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
