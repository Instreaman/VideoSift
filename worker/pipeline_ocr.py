"""Recognize a bounded group of source frames using one isolated CPU session."""

import json
import runpy
import sys
from pathlib import Path


def recognize(engine, file, mode):
    import numpy as np

    if mode not in {"standard", "deep"} or file.stat().st_size != 320 * 180 * 3:
        raise ValueError("Invalid frame")
    image = np.fromfile(file, dtype=np.uint8).reshape(180, 320, 3)[:, :, ::-1].copy()
    lines = list(engine.recognize_image(image))
    if mode == "deep":
        # Keep complete lines in view during the higher-scale pass.
        enlarged = np.repeat(np.repeat(image, 2, axis=0), 2, axis=1)
        lines.extend(engine.recognize_image(enlarged))
    selected = list(dict.fromkeys(text.strip() for text in lines if text.strip()))
    payload = json.dumps(selected, ensure_ascii=False).encode("utf-8")
    if len(selected) > 32 or len(payload) > 16384:
        raise ValueError("Frame evidence exceeds budget")
    return payload


def main(argv):
    batch = argv[0] == "--batch"
    if batch:
        _, models, mode, *files = argv
    else:
        models, file, mode = argv
        files = [file]
    if not 1 <= len(files) <= 4 or mode not in {"standard", "deep"}:
        raise ValueError("Invalid OCR request")
    engine = runpy.run_path(str(Path(__file__).with_name("cpu_inference.py")))["CpuInference"](
        Path(models)
    )
    for index, file in enumerate(files):
        payload = recognize(engine, Path(file), mode)
        if batch:
            payload = b"[" + str(index).encode("ascii") + b"," + payload + b"]\n"
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
