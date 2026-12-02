"""Measure local CPU models on an authorized PCM sample and a generated image."""

import argparse
import ctypes
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import unicodedata
from pathlib import Path
from time import perf_counter

from cpu_inference import SAMPLE_RATE, CpuInference, read_pcm


def peak_bytes() -> int:
    if sys.platform != "win32":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024

    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("faults", wintypes.DWORD),
            ("peak_working_set", ctypes.c_size_t),
            ("other", ctypes.c_size_t * 7),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    if not kernel.K32GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.size
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_working_set


def normalized(text: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFC", text).lower()
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )


def cer(reference: str, actual: str) -> float:
    reference = normalized(reference)
    if not reference:
        raise ValueError("Expected a nonempty reference")
    row = list(range(len(reference) + 1))
    for index, emitted in enumerate(normalized(actual), 1):
        new_row = [index]
        for pos, expected in enumerate(reference, 1):
            new_row.append(min(row[pos] + 1, new_row[-1] + 1, row[pos - 1] + (emitted != expected)))
        row = new_row
    return row[-1] / len(reference)


def timed(call):
    start = perf_counter()
    return call(), perf_counter() - start


def measure(root: Path, audio: Path, reference: str) -> dict:
    import cv2
    import numpy as np

    samples = read_pcm(audio)
    ocr_reference = "VideoSift 2026"
    image = np.full((240, 720, 3), 255, dtype=np.uint8)
    cv2.putText(image, ocr_reference, (35, 130), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 4)
    engine = CpuInference(root)
    try:
        _, load_asr = timed(engine.warm_asr)
        text, first_asr = timed(lambda: engine.transcribe(samples))
        regions, first_vad = timed(lambda: engine.speech_regions(samples))
        lines, first_ocr = timed(lambda: engine.recognize_image(image))
        if (
            not text
            or not regions
            or not lines
            or engine.speech_regions(np.zeros(16000, np.float32))
        ):
            raise ValueError(
                "Expected transcription, speech regions and OCR, and no speech in silence"
            )
        repeats = [
            (
                timed(lambda: engine.transcribe(samples))[1],
                timed(lambda: engine.speech_regions(samples))[1],
                timed(lambda: engine.recognize_image(image))[1],
            )
            for _ in range(5)
        ]
        sec = len(samples) / SAMPLE_RATE
        return {
            "audio_seconds": sec,
            "audio_pcm_sha256": hashlib.sha256(
                samples.astype("<f4", copy=False).tobytes()
            ).hexdigest(),
            "image_sha256": hashlib.sha256(image.tobytes()).hexdigest(),
            "asr_cer": cer(reference, text),
            "ocr_cer": cer(ocr_reference, " ".join(lines)),
            "speech_regions": regions,
            "asr_verify_and_load_seconds": load_asr,
            "first_asr_seconds": first_asr,
            "first_vad_seconds": first_vad,
            "first_ocr_seconds": first_ocr,
            "warm_asr_rtf": [run[0] / sec for run in repeats],
            "warm_vad_seconds": [run[1] for run in repeats],
            "warm_ocr_seconds": [run[2] for run in repeats],
            "process_peak_bytes": peak_bytes(),
        }
    finally:
        engine.release()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_root", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("reference")
    parser.add_argument("--single", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.single:
        print(json.dumps(measure(args.model_root, args.audio, args.reference)))
        return

    command = [sys.executable, __file__, *sys.argv[1:], "--single"]
    trials = []
    for _ in range(3):
        start = perf_counter()
        run = subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
        trial = json.loads(run.stdout.splitlines()[-1])
        trial["process_total_seconds"] = perf_counter() - start
        trials.append(trial)
    rtfs = sorted(rtf for trial in trials for rtf in trial["warm_asr_rtf"])
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "asr_rtf_p50": statistics.median(rtfs),
                "asr_rtf_p95": rtfs[-1],
                "trials": trials,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
