"""Read only raw, source-image keyed observations for the frozen CPU model pair."""

import hashlib
import json
import re

MODELS = {
    "pix": {
        "model_revision": "bea257edb2653f2ae413b084f2ac0e8299d08df0",
        "runner_freeze_sha256": "2312079ba3e751b8776c933f2df5d13503c0c5053839bb3ad1cc62b384c6b319",
        "providers": ["CPUExecutionProvider"],
        "packages": {
            "onnxruntime": "1.24.4",
            "pillow": "13.0.0",
            "numpy": "2.5.5",
            "tokenizers": "0.21.4",
        },
    },
    "paddle": {
        "model_revision": "0572450e501be9eb1b1cdb7e00fccf4b22fab4df",
        "runner_freeze_sha256": "b008a59652f66d1de08361b757b38714c782dd3c505568ba6076b6baa42a876b",
        "paddle": "3.0.0 CPU",
        "processor_source": "paddlex==3.0.0",
        "threads": 4,
        "timeout_seconds": 60,
    },
}


def load_predictions(model, manifest, receipt, details, expected_receipt_hash):
    """The expected hash must come from the trusted local inference-cache inventory."""
    if max(map(len, (receipt, details, manifest))) > 8 * 1024 * 1024:
        raise ValueError("Formula observation cache exceeds limit")

    def checksum(data):
        return hashlib.sha256(data).hexdigest()

    if checksum(receipt) != expected_receipt_hash:
        raise ValueError("Formula inference receipt changed")
    stamp = json.loads(receipt)
    if any(stamp.get(k) != v for k, v in MODELS[model].items()):
        raise ValueError("Formula model configuration differs")
    if stamp["details_sha256"] != checksum(details) or stamp["manifest_sha256"] != checksum(
        manifest
    ):
        raise ValueError("Formula inputs or outputs changed")
    cases = json.loads(manifest)["cases"]
    expected = {row["id"]: row["sha256"] for row in cases}
    if len(expected) != len(cases) or len(expected) != stamp["cases"] or len(expected) > 4096:
        raise ValueError("Invalid formula cache inventory")
    output = {}
    for line in details.splitlines():
        row = json.loads(line)
        image_hash = expected.pop(row["id"], None)
        if (
            not image_hash
            or row["image_sha256"] != image_hash
            or not re.fullmatch("[a-f0-9]{64}", image_hash)
        ):
            raise ValueError("Formula observation belongs to a different image")
        latex = row["latex"]
        if not isinstance(latex, str) or len(latex) > 8192:
            raise ValueError("Invalid formula observation")
        if image_hash in output and output[image_hash] != latex:
            raise ValueError("Conflicting observations for identical formula input")
        output[image_hash] = latex
    if expected:
        raise ValueError("Missing formula observation")
    return output
