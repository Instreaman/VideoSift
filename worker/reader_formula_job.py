"""One supervised, offline source-crop inference or two-model corroboration."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from threading import Timer

sys.path.insert(0, str(Path(__file__).resolve().parent))


def raw(model, models, source, key):
    from cpu_inference import ModelFile
    from reader_visual.formula_files import PADDLE, PIX

    if model not in {"pix", "paddle"} or not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("Invalid formula request")
    image = source / "model-inputs" / f"{key}.png"
    with image.open("rb") as f:
        data = f.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != key:
        raise ValueError("Source crop changed")
    root = models / ("pix2text-mfr" if model == "pix" else "pp-formulanet-s")
    for name, (size, digest) in (PIX if model == "pix" else PADDLE).items():
        ModelFile(name, digest, size).verify(root)
    if model == "pix":
        from reader_visual.pix_cpu import predict
    else:
        os.environ.update(
            OMP_NUM_THREADS="4",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="4",
            FLAGS_use_mkldnn="0",
            FLAGS_enable_pir_api="1",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
            TOKENIZERS_PARALLELISM="false",
        )
        from reader_visual.paddle_cpu import predict
    infer = predict(root, image)
    # This worker owns one opaque model call. Its Rust parent separately bounds startup.
    timeout = Timer(60, os._exit, args=(124,))
    timeout.daemon = True
    timeout.start()
    try:
        latex = infer()
    finally:
        timeout.cancel()
        timeout.join()
    if not isinstance(latex, str) or len(latex.encode()) > 8192:
        raise ValueError("Invalid formula output")
    return {"image_sha256": key, "latex": latex}


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "merge":
        from reader_visual.factors import corroborate

        data = sys.stdin.buffer.read(128 * 1024 + 1)
        if len(data) > 128 * 1024:
            raise ValueError("Oversized formula result")
        job = json.loads(data)
        return corroborate(job["regions"], job["pix"], job["paddle"])
    if len(sys.argv) != 5:
        raise ValueError("Expected a single inference crop")
    model, models, directory, key = sys.argv[1:]
    answer = raw(model, Path(models), Path(directory), key)
    # Native libraries can write diagnostics to stdout. Only the fixed task slot is used as data.
    with (Path(directory) / f"{model}-{key}.json").open("x", encoding="utf8") as target:
        json.dump(answer, target, ensure_ascii=False)
    return None


if __name__ == "__main__":
    try:
        result = main()
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    except (OSError, ImportError, TypeError, ValueError, RuntimeError, KeyError):
        print("Could not verify source crop or formula CPU runtime", file=sys.stderr)
        sys.exit(1)
