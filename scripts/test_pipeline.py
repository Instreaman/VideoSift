"""Exercise the shipped CLI with generated local media and optional desktop control."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from test_core_endpoint import request, wait_state

ROOT = Path(__file__).resolve().parents[1]


def checked(argv, **kwargs):
    result = subprocess.run(argv, capture_output=True, timeout=180, **kwargs)
    if result.returncode:
        raise RuntimeError(
            f"{Path(argv[0]).name} exited {result.returncode}: "
            + (result.stdout + result.stderr)[-2400:].decode("utf-8", "replace")
        )
    return result.stdout


def clock(ms):
    return f"{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def verify(options, base):
    store = base / "store"
    store.mkdir()
    worker = base / "worker"
    worker.mkdir()
    for name in ["main.py", "protocol.py"]:
        shutil.copyfile(ROOT / "worker" / name, worker / name)
    shutil.copyfile(ROOT / "tests/support/pipeline_cpu.py", worker / "cpu_inference.py")
    shutil.copyfile(ROOT / "tests/support/pipeline_ocr.py", worker / "pipeline_ocr.py")
    video = base / "lesson.mkv"
    checked(
        [
            options.ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=4:d=2,drawbox=x=70:y=40:w=70:h=60:color=white:t=fill",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            "-threads",
            "1",
            video,
        ]
    )
    captions = base / "lesson.vtt"
    captions.write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n步骤：核对测量值\n", encoding="utf-8"
    )
    runtime = [
        "--ffmpeg",
        options.ffmpeg,
        "--ffprobe",
        options.ffprobe,
        "--worker-python",
        sys.executable,
        "--worker-dir",
        worker,
        "--models",
        base,
    ]
    cli = [options.cli, "--data-dir", store]

    def enqueue(mode, subtitle=True, paused=False, source=video):
        opts = ["--mode", mode, "--root", base, "--video", source.name]
        if subtitle:
            opts.extend(["--captions", captions.name])
        if paused:
            opts.append("--paused")
        return json.loads(checked([*cli, "pipeline", "enqueue", *opts]))["task_id"]

    exports = base / "exports"
    exports.mkdir()
    if options.dotnet:
        assert enqueue("standard") == "1"
        assert enqueue("deep", paused=True) == "2"
    expected_exports = {}
    for mode, subtitle in [("fast", True), ("fast", False), ("standard", True), ("deep", True)]:
        task = enqueue(mode, subtitle)
        state = json.loads(checked([*cli, "pipeline", "run", task, *runtime]))
        assert (state["task_id"], state["state"], state["mode"], state["attempt"]) == (
            task,
            "succeeded",
            mode,
            1,
        )
        evidence = json.loads(checked([*cli, "knowledge", "evidence", task]))
        raw = checked([*cli, "knowledge", "result", task])
        result = json.loads(raw)
        spans = {span["evidence_id"]: span for span in evidence["evidence"]}
        expected = (
            [("步骤：核对测量值", "subtitle", 0, 1000)]
            if subtitle
            else [("Synthetic audio observation", "asr", 0, 500)]
        )
        if mode != "fast":
            expected.append(("术语：CPU=Central processing unit", "ocr", 0, 1))
        if mode == "deep":
            expected.append(("公式：f=1/T", "ocr", 0, 1))
        assert sorted(
            (s["text"], s["origin"], s["start_ms"], s["end_ms"]) for s in evidence["evidence"]
        ) == sorted(expected)
        citations = result["citations"]
        assert sorted(c["evidence_id"] for c in citations) == sorted(spans)
        assert (
            result["summary"]["video_id"] == state["video_id"]
            and result["summary"]["task_id"] == task
        )
        for citation in result["citations"]:
            source = spans[citation["evidence_id"]]
            assert source["text"] == citation["quote"]
            assert (source["start_ms"], source["end_ms"]) == (
                citation["start_ms"],
                citation["end_ms"],
            )
        kinds = {note["kind"] for note in result["notes"]}
        assert ("term" in kinds) == (mode != "fast")
        assert ("formula" in kinds) == (mode == "deep")
        case = f"{mode}-{'captions' if subtitle else 'audio'}"
        (exports / f"{case}.json").write_bytes(raw)
        expected_exports[case] = expected
        print(f"{case}: verified {len(citations)} citations against fixture text and source times")

    if options.dotnet:
        (base / "hold").touch()
        env = os.environ | {
            "XDG_RUNTIME_DIR": str(base),
            "VIDEOSIFT_TEST_PIPELINE": str(base / "release"),
            "VIDEOSIFT_TEST_NOTES": str(exports),
        }
        service = subprocess.Popen([*cli, "pipeline", "serve", *runtime], env=env)
        try:
            # Start the UI test only after the real worker has reached its controlled checkpoint.
            until = time.monotonic() + 20
            while not (base / "entered").exists():
                if service.poll() is not None or time.monotonic() >= until:
                    raise RuntimeError(f"Core did not reach OCR (service exit {service.poll()})")
                time.sleep(0.05)
            output = checked(
                [
                    options.dotnet,
                    "test",
                    "desktop/VideoSift.slnx",
                    "-c",
                    "Release",
                    "--no-build",
                    "--filter",
                    "FullyQualifiedName~IntegratedCoreTests",
                    "--logger",
                    "console;verbosity=normal",
                ],
                env=env,
                cwd=ROOT,
            )
            print(output.decode("utf-8", "replace"))
        except Exception:
            with closing(sqlite3.connect(store / "tasks.sqlite3")) as db:
                print(
                    "Durable job state at failure:",
                    db.execute(
                        "SELECT t.id,t.state,t.checkpoint,p.attempts,p.error "
                        "FROM processing_task t JOIN pipeline_task p ON p.task_id=t.id"
                    ).fetchall(),
                    flush=True,
                )
            raise
        finally:
            service.terminate()
            service.wait(timeout=10)
        assert json.loads(checked([*cli, "pipeline", "status", "1"]))["state"] == "succeeded"
        assert json.loads(checked([*cli, "pipeline", "status", "2"]))["state"] == "cancelled"
        assert json.loads(checked([*cli, "knowledge", "result", "1"]))["summary"]["task_id"] == "1"
        with closing(sqlite3.connect(store / "tasks.sqlite3")) as db:
            assert db.execute(
                "SELECT output_ref, EXISTS(SELECT 1 FROM knowledge_request WHERE task_id=2) "
                "FROM processing_task WHERE id=2"
            ).fetchone() == (None, 0)
        for case, expected in expected_exports.items():
            lines = (exports / f"{case}.txt").read_text(encoding="utf-8").splitlines()
            for quote, _, start, end in expected:
                assert f"{clock(start)}–{clock(end)}  {quote}" in lines
            print(f"{case}: read back {len(expected)} source quotations from desktop text export")
        (base / "hold").unlink()
        print("Real desktop task actions, durable pause/resume and active cancellation passed")
    embedded = base / "embedded.mkv"
    checked(
        [
            options.ffmpeg,
            "-v",
            "error",
            "-i",
            video,
            "-i",
            captions,
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            embedded,
        ]
    )
    task = enqueue("fast", subtitle=False, source=embedded)
    checked([*cli, "pipeline", "run", task, *runtime])
    spans = json.loads(checked([*cli, "knowledge", "evidence", task]))["evidence"]
    assert (
        len(spans) == 1
        and spans[0]["origin"] == "subtitle"
        and spans[0]["text"] == "步骤：核对测量值"
    )
    print("Embedded subtitles selected before audio")

    changing = base / "six-frames.mkv"
    checked(
        [
            options.ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=2:duration=3",
            "-threads",
            "1",
            "-c:v",
            "ffv1",
            changing,
        ]
    )
    marker = base / "observe-batches"
    marker.touch()
    visual = enqueue("standard", source=changing)
    checked([*cli, "pipeline", "run", visual, *runtime])
    marker.unlink()
    assert (base / "batches").read_text(encoding="ascii").splitlines() == ["4", "2"]
    spans = json.loads(checked([*cli, "knowledge", "evidence", visual]))["evidence"]
    assert [(s["start_ms"], s["end_ms"]) for s in spans if s["origin"] == "ocr"] == [
        (start, start + 1) for start in range(0, 3000, 500)
    ]
    print("Two bounded OCR batches retained six original frame timestamps")

    # The controlled Worker reports 0..500 ms relative to each 60-second audio chunk.
    long_audio = base / "two-chunks.wav"
    checked(
        [
            options.ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=61",
            "-ar",
            "16000",
            "-ac",
            "1",
            long_audio,
        ]
    )
    task = enqueue("fast", subtitle=False, source=long_audio)
    checked([*cli, "pipeline", "run", task, *runtime])
    result = json.loads(checked([*cli, "knowledge", "result", task]))
    assert sorted((c["start_ms"], c["end_ms"], c["quote"]) for c in result["citations"]) == [
        (0, 500, "Synthetic audio observation"),
        (60_000, 60_500, "Synthetic audio observation"),
    ]
    print("Second ASR chunk cited at 60000..60500 ms on the original timeline")

    interrupted = enqueue("standard")
    gate = base / "release"
    gate.unlink(missing_ok=True)
    entered = base / "entered"
    entered.unlink(missing_ok=True)
    (base / "hold").touch()
    proc = subprocess.Popen(
        [*cli, "pipeline", "run", interrupted, *runtime], stdout=subprocess.DEVNULL
    )
    try:
        until = time.monotonic() + 20
        while not entered.exists():
            if proc.poll() is not None or time.monotonic() >= until:
                raise RuntimeError("Did not reach the OCR checkpoint")
            time.sleep(0.05)
    finally:
        proc.kill()
        proc.wait(timeout=10)
        gate.touch()
    env = os.environ | {"XDG_RUNTIME_DIR": str(base)}
    proc = subprocess.Popen([*cli, "pipeline", "serve", *runtime], env=env)
    try:
        first = wait_state(base, proc, interrupted, "interrupted")
        assert first["attempt"] == 1 and first["stage"] == "ocr"
        assert request(base, interrupted, "task.resume")["state"] == "queued"
        assert wait_state(base, proc, interrupted, "succeeded")["attempt"] == 2
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert (
        json.loads(checked([*cli, "knowledge", "result", interrupted]))["summary"]["task_id"]
        == interrupted
    )
    print("Interrupted execution recovered after an explicit resume and exported verified output")
    stale = enqueue("fast")
    captions.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nother\n", encoding="utf-8")
    failed = subprocess.run(
        [*cli, "pipeline", "run", stale, *runtime], capture_output=True, timeout=30
    )
    assert failed.returncode == 1 and json.loads(failed.stdout)["error"]["code"] == "source"
    print("Changed source snapshot rejected")
    with captions.open("wb") as oversized:
        oversized.truncate(1024 * 1024 + 1)
    rejected = subprocess.run(
        [
            *cli,
            "pipeline",
            "enqueue",
            "--root",
            base,
            "--video",
            video.name,
            "--captions",
            captions.name,
        ],
        capture_output=True,
        timeout=10,
    )
    assert rejected.returncode != 0
    print("Oversized sidecar rejected during intake")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cli", "ffmpeg", "ffprobe"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--dotnet", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="vs7-") as temp:
        verify(args, Path(temp).resolve())


if __name__ == "__main__":
    main()
