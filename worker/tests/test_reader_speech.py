import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "reader_speech_worker.py"
WORKER = runpy.run_path(str(ENTRY))


def run_request(work, request):
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(ENTRY),
            "--model-root",
            str(work),
            "--input-dir",
            str(work),
        ],
        input=json.dumps(request).encode(),
        capture_output=True,
        timeout=15,
    )


def cached_request(root):
    caption = b"WEBVTT\n\n00:00:00.000 --> 00:00:03.000\nEach box contains four red balls.\n"
    (root / "captions.vtt").write_bytes(caption)
    video_hash = hashlib.sha256(b"synthetic").hexdigest()
    caption_hash = hashlib.sha256(caption).hexdigest()
    identity = {
        "profile": WORKER["PROFILE"],
        "models": WORKER["MODELS"],
        "packages": WORKER["PACKAGES"],
        "video_sha256": video_hash,
        "captions_sha256": caption_hash,
        "duration_ms": 3000,
    }
    words = [
        [word, i * 420, (i + 1) * 420, 0]
        for i, word in enumerate("each box contains four red balls".split())
    ]
    data = {
        "words": words,
        "alternate_words": words,
        "alignment": [
            {
                "index": 1,
                "original_start_ms": 0,
                "original_end_ms": 3000,
                "start_ms": 0,
                "end_ms": 3000,
                "status": "supported",
            }
        ],
        "embedded": True,
        "screens": [],
        "contrast_windows": [],
        "local_windows": {},
        "acoustic_windows": {"candidates": [], "windows": {}},
        "alternate_windows": {"windows": {}},
    }
    raw = json.dumps({"identity": identity, "observations": data}).encode()
    (root / "observations.json").write_bytes(raw)
    return {
        "mode": "cached",
        "video_sha256": video_hash,
        "captions_sha256": caption_hash,
        "duration_ms": 3000,
        "cache_sha256": hashlib.sha256(raw).hexdigest(),
    }


def test_reader_worker_reconstructs_literal_members_from_raw_clocks(tmp_path):
    result = run_request(tmp_path, cached_request(tmp_path))
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert len(data["cards"]) == 1
    card = data["cards"][0]
    assert card["segment"]["text"] == "Each box contains four red balls."
    assert card["members"] == [{"unit_index": 0, "text": card["segment"]["text"]}]
    assert card["source_unit_indices"] == [0]
    assert data["units"][0]["end_ms"] == 2520
    assert data["configuration_cards"] == []


def test_reader_worker_rejects_changed_source_cache_and_unexpected_notes(tmp_path):
    request = cached_request(tmp_path)
    mismatched = dict(request, video_sha256="e" * 64)
    assert run_request(tmp_path, mismatched).returncode != 0
    assert run_request(tmp_path, dict(request, notes=[])).returncode != 0
    path = tmp_path / "observations.json"
    content = path.read_bytes()
    path.write_bytes(content + b" ")
    assert run_request(tmp_path, request).returncode != 0
    bundle = json.loads(content)
    bundle["observations"]["cards"] = []
    raw = json.dumps(bundle).encode()
    path.write_bytes(raw)
    assert (
        run_request(
            tmp_path, dict(request, cache_sha256=hashlib.sha256(raw).hexdigest())
        ).returncode
        != 0
    )
