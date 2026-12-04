"""Opt-in paired benchmark of the shipping CLI, using a frozen local synthetic clip."""

import argparse
import hashlib
import json
import statistics
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path


def fingerprint(value):
    return hashlib.sha256(value).hexdigest()


def run_json(cmd):
    return json.loads(subprocess.check_output(cmd, timeout=240))


def measure(args, mode, scratch):
    import psutil

    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        cli = [args.cli, "--data-dir", directory]
        job = run_json(
            [
                *cli,
                "pipeline",
                "enqueue",
                "--mode",
                mode,
                "--root",
                args.video.parent,
                "--video",
                args.video.name,
            ]
        )
        start = time.perf_counter()
        process = subprocess.Popen(
            [
                *cli,
                "pipeline",
                "run",
                job["task_id"],
                "--ffmpeg",
                args.ffmpeg,
                "--ffprobe",
                args.ffprobe,
                "--worker-dir",
                args.worker_dir,
                "--worker-python",
                args.worker_python,
                "--models",
                args.models,
            ],
            stdout=subprocess.PIPE,
        )
        peak = 0
        try:
            root = psutil.Process(process.pid)
            while process.poll() is None:
                if time.perf_counter() - start > 240:
                    raise TimeoutError("Pipeline measurement exceeded its time budget")
                rss = 0
                with suppress(psutil.NoSuchProcess):
                    for member in [root, *root.children(recursive=True)]:
                        with suppress(psutil.NoSuchProcess):
                            rss += member.memory_info().rss
                peak = max(peak, rss)
                time.sleep(0.05)
        finally:
            if process.poll() is None:
                with suppress(psutil.NoSuchProcess):
                    for member in reversed(psutil.Process(process.pid).children(recursive=True)):
                        with suppress(psutil.NoSuchProcess):
                            member.kill()
                process.kill()
            stdout, _ = process.communicate()
        seconds = time.perf_counter() - start
        status = json.loads(stdout)
        if process.returncode or status["state"] != "succeeded":
            raise RuntimeError(f"Pipeline failed at {status.get('stage')}: {status.get('error')}")
        result = run_json([*cli, "knowledge", "result", job["task_id"]])
        evidence = run_json([*cli, "knowledge", "evidence", job["task_id"]])
        spans = {s["evidence_id"]: s for s in evidence["evidence"]}
        if sorted(c["evidence_id"] for c in result["citations"]) != sorted(spans):
            raise ValueError("Fixed sample must cite every observed span once")
        speech = [s["text"] for s in spans.values() if s["origin"] == "asr"]
        observed = {
            (s["text"].replace(" ", ""), s["start_ms"], s["end_ms"])
            for s in spans.values()
            if s["origin"] == "ocr"
        }
        boards = {(f"RATE{42 + i}", i * 1000, i * 1000 + 1) for i in range(4)}
        if speech != ["今天我们测试中文语音识别"] or observed != (
            set() if mode == "fast" else boards
        ):
            raise ValueError("Fixed sample text, board timestamp or point coverage changed")
        for c in result["citations"]:
            s = spans[c["evidence_id"]]
            if (c["quote"], c["start_ms"], c["end_ms"]) != (s["text"], s["start_ms"], s["end_ms"]):
                raise ValueError("Citation differs from the source evidence")
        encoded = json.dumps([result, evidence], sort_keys=True, ensure_ascii=False).encode()
        return {
            "seconds": seconds,
            "peak_tree_rss_bytes": peak,
            "output_sha256": fingerprint(encoded),
            "evidence": [
                [s["origin"], s["text"], s["start_ms"], s["end_ms"]] for s in evidence["evidence"]
            ],
            "citations": len(result["citations"]),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in (
        "cli",
        "video",
        "ffmpeg",
        "ffprobe",
        "worker-dir",
        "worker-python",
        "models",
        "output",
    ):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.absolute())
    identity = {
        "video": fingerprint(args.video.read_bytes()),
        "models": {
            p.name: fingerprint(p.read_bytes())
            for p in sorted([*args.models.glob("*.onnx"), args.models / "tokens.txt"])
        },
    }
    previous = json.loads(args.compare.read_bytes()) if args.compare else None
    if previous and previous["identity"] != identity:
        raise ValueError("Input or model changed between runs")
    report = {"identity": identity, "runs": {}}
    for mode in ("fast", "standard", "deep"):
        trials = [measure(args, mode, tempfile.gettempdir()) for _ in range(3)]
        expected = (previous["runs"][mode] if previous else trials)[0]["output_sha256"]
        if any(t["output_sha256"] != expected for t in trials):
            raise ValueError(f"{mode}: note or evidence changed")
        report["runs"][mode] = trials
        times = sorted(t["seconds"] for t in trials)
        print(
            mode,
            "p50",
            round(statistics.median(times), 3),
            "p95",
            round(times[-1], 3),
            "citations",
            trials[0]["citations"],
            flush=True,
        )
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
