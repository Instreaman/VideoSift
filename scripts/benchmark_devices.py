"""Opt-in recognizer-only comparison on explicit OpenVINO devices (no AUTO fallback)."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from itertools import groupby
from pathlib import Path


def trial(model_path, tensor_path, device):
    import numpy as np
    import onnxruntime as ort
    import openvino as ov

    tensor = np.load(tensor_path, allow_pickle=False)
    cfg = ort.SessionOptions()
    cfg.intra_op_num_threads = 1
    cfg.inter_op_num_threads = 1
    reference = ort.InferenceSession(str(model_path), cfg, providers=["CPUExecutionProvider"])
    alphabet = ["", *reference.get_modelmeta().custom_metadata_map["character"].splitlines(), " "]

    def decode(logits):
        return "".join(alphabet[i] for i, _ in groupby(logits.argmax(-1)[0]) if i)

    reference_text = decode(reference.run(None, {reference.get_inputs()[0].name: tensor})[0])
    if reference_text.replace(" ", "") != "RATE42":
        raise ValueError(f"Unexpected CPU reference: {reference_text}")
    core = ov.Core()
    if device not in core.available_devices:
        return {"available": False, "reason": "device not enumerated"}
    start = time.perf_counter()
    model = core.read_model(model_path)
    model.reshape({model.input(0): tensor.shape})
    options = {"PERFORMANCE_HINT": "LATENCY"}
    if device == "CPU":
        options["INFERENCE_NUM_THREADS"] = 1
    compiled = core.compile_model(model, device, options)
    actual = compiled.get_property("EXECUTION_DEVICES")
    if not actual or any(d.split(".")[0] != device for d in actual):
        raise RuntimeError("Unexpected execution device")
    request = compiled.create_infer_request()
    load = time.perf_counter() - start
    times = []
    texts = []
    for _ in range(6):
        start = time.perf_counter()
        raw = request.infer([tensor])[compiled.output(0)]
        times.append(time.perf_counter() - start)
        texts.append(decode(raw))
    return {
        "available": True,
        "execution_devices": actual,
        "load_s": load,
        "first_s": times[0],
        "warm_s": times[1:],
        "reference": reference_text,
        "texts": texts,
        "all_match": all(t == reference_text for t in texts),
        "openvino": ov.get_version(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("tensor", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=["CPU", "GPU", "NPU"])
    args = parser.parse_args()
    if args.device:
        print(json.dumps(trial(args.model, args.tensor, args.device)))
        return
    report = {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "tensor_sha256": hashlib.sha256(args.tensor.read_bytes()).hexdigest(),
        "devices": {},
    }
    for device in ("CPU", "GPU", "NPU"):
        trials = []
        for _ in range(3):
            cmd = [sys.executable, __file__, *sys.argv[1:], "--device", device]
            try:
                run = subprocess.run(
                    cmd,
                    timeout=180,
                    capture_output=True,
                    check=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                trials.append(json.loads(run.stdout.strip().splitlines()[-1]))
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                # Keep local diagnostics, including native driver compile failures.
                trials.append(
                    {"available": False, "reason": str(exc.stderr or type(exc).__name__)[-1200:]}
                )
                break
            if not trials[-1]["available"]:
                break
        report["devices"][device] = trials
        print(device, trials[-1], flush=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if any(
        not run["all_match"]
        for trials in report["devices"].values()
        for run in trials
        if run["available"]
    ):
        raise SystemExit("A device produced text different from the CPU reference")


if __name__ == "__main__":
    main()
