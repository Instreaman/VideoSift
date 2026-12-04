"""Exercise the real current-user endpoint on an isolated test runner."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def connect(base):
    if os.name == "nt":
        with open(r"\\.\pipe\VideoSift.Core", "r+b", buffering=0) as pipe:
            yield pipe
    else:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            sock.connect(str(base / "videosift" / "core.sock"))
            with sock.makefile("rwb", buffering=0) as stream:
                yield stream


def exchange(stream, method, params, request):
    payload = {"jsonrpc": "2.0", "id": request, "method": method, "params": params}
    stream.write(json.dumps(payload).encode() + b"\n")
    reply = json.loads(stream.readline(1048577))
    assert reply["id"] == request
    return reply


def hello(stream, version="0.1.0"):
    return exchange(
        stream,
        "system.handshake",
        {
            "protocol_version": version,
            "client_name": "cli",
            "task_id": None,
            "capabilities": ["task.get", "task.pause", "task.cancel", "task.resume"],
        },
        "hello",
    )


def request(base, task, method):
    with connect(base) as stream:
        assert method in hello(stream)["result"]["capabilities"]
        return exchange(stream, method, {"protocol_version": "0.1.0", "task_id": task}, "action")[
            "result"
        ]


def wait_state(base, proc, task, state):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Core exited early ({proc.returncode})")
        try:
            result = request(base, task, "task.get")
            if result["state"] == state:
                return result
        except (FileNotFoundError, ConnectionRefusedError):
            pass
        time.sleep(0.05)
    raise RuntimeError(f"Task {task} did not reach {state}")


def smoke(binary, base):
    store = base / "store"
    store.mkdir()
    (base / "clip").write_bytes(b"synthetic input for paused task")
    cli = [binary, "--data-dir", store, "pipeline"]
    row = json.loads(
        subprocess.check_output(
            [*cli, "enqueue", "--root", base, "--video", "clip", "--paused"], timeout=10
        )
    )
    assert row["state"] == "paused"
    runtime = [
        "--ffmpeg",
        sys.executable,
        "--ffprobe",
        sys.executable,
        "--worker-python",
        sys.executable,
        "--worker-dir",
        base,
        "--models",
        base,
    ]
    proc = subprocess.Popen(
        [*cli, "serve", *runtime], env=os.environ | {"XDG_RUNTIME_DIR": str(base)}
    )
    try:
        assert wait_state(base, proc, "1", "paused")["video_id"] == row["video_id"]
        with connect(base) as stream:
            mismatch = hello(stream, "2.0")["error"]
            assert mismatch["code"] == 1009 and not stream.readline()
            assert mismatch["data"]["details"]["reason"] == "protocol_version_mismatch"
        with connect(base) as stream:
            fields = {"protocol_version": "0.1.0", "task_id": "1"}
            assert "error" in exchange(stream, "task.cancel", fields, "early")
            hello(stream)
            assert exchange(stream, "task.get", fields, "q")["result"]["state"] == "paused"
            assert "error" in exchange(stream, "task.cancel", fields, "q")
            assert exchange(stream, "task.get", fields, "after")["result"]["state"] == "paused"
        assert request(base, "1", "task.cancel")["state"] == "cancelled"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert (
        json.loads(subprocess.check_output([*cli, "status", "1"], timeout=10))["state"]
        == "cancelled"
    )
    print("Real endpoint, handshake rejection, duplicate ID and durable cancellation verified")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(
        prefix="vs7-", dir="/tmp" if sys.platform == "darwin" else None
    ) as tmp:
        smoke(Path(sys.argv[1]).resolve(), Path(tmp).resolve())
