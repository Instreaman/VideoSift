"""Offline CPU inference over local, caller-owned inputs."""

import hashlib
import io
import os
import re
import stat
import wave
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 16_000
MAX_AUDIO_SECONDS = 60
MAX_IMAGE_PIXELS = 4_000_000
MAX_WAV_BYTES = SAMPLE_RATE * MAX_AUDIO_SECONDS * 2 + 65536


@dataclass(frozen=True)
class ModelFile:
    name: str
    digest: str
    max_bytes: int
    git_blob: bool = False

    def verify(self, root: Path) -> Path:
        path = root / self.name
        try:
            if not path.is_file() or path.is_symlink():
                raise ValueError
            with path.open("rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= self.max_bytes:
                    raise ValueError
                if self.git_blob:
                    digest = hashlib.sha1(usedforsecurity=False)
                    digest.update(f"blob {info.st_size}\0".encode("ascii"))
                else:
                    digest = hashlib.sha256()
                remaining = info.st_size
                while remaining:
                    chunk = handle.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError
                    remaining -= len(chunk)
                    digest.update(chunk)
                if handle.read(1) or digest.hexdigest() != self.digest:
                    raise ValueError
        except (OSError, ValueError):
            raise ValueError(f"Unavailable or mismatched model artifact: {self.name}") from None
        return path


ASR = ModelFile(
    "model.int8.onnx", "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51", 239233841
)
TOKENS = ModelFile("tokens.txt", "2cfc92fc2ff26aaa690b7c01fd96b41109413881", 315894, True)
VAD = ModelFile("silero_vad.onnx", "b3e3a900c0d70e67b5e2b90a33ad856ee7947930", 2327524, True)
DET = ModelFile(
    "ch_PP-OCRv4_det_mobile.onnx",
    "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    10 * 1024 * 1024,
)
REC = ModelFile(
    "ch_PP-OCRv4_rec_mobile.onnx",
    "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
    32 * 1024 * 1024,
)
CLS = ModelFile(
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    10 * 1024 * 1024,
)


def read_pcm(source: Path | bytes):
    """Read mono 16 kHz signed PCM with a strict frame budget."""
    import numpy as np

    try:
        with wave.open(
            io.BytesIO(source) if isinstance(source, bytes) else str(source), "rb"
        ) as audio:
            count = audio.getnframes()
            if (
                audio.getframerate() != SAMPLE_RATE
                or audio.getnchannels() != 1
                or audio.getsampwidth() != 2
                or not 0 < count <= SAMPLE_RATE * MAX_AUDIO_SECONDS
            ):
                raise ValueError
            samples = audio.readframes(count)
            if len(samples) != count * 2:
                raise ValueError
    except (OSError, EOFError, ValueError, wave.Error):
        raise ValueError("Expected bounded mono 16 kHz signed 16-bit PCM WAV") from None
    return np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0


class CpuInference:
    """One sequential owner for reusable CPU sessions in a private model directory."""

    def __init__(self, model_root: Path):
        self.model_root = model_root
        self.recognizer = None
        self.ocr_engine = None
        self.vad_config = None
        self.vad_detector = None

    def release(self) -> None:
        self.recognizer = None
        self.ocr_engine = None
        self.vad_detector = None
        self.vad_config = None

    def warm_asr(self, language: str = "zh") -> None:
        if self.recognizer is not None and self.asr_language == language:
            return
        model = ASR.verify(self.model_root)
        tokens = TOKENS.verify(self.model_root)
        import sherpa_onnx

        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), num_threads=1, language=language, provider="cpu"
        )
        self.asr_language = language

    def transcribe(self, samples, language: str = "zh") -> str:
        self.warm_asr(language)
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self.recognizer.decode_stream(stream)
        return re.sub(r"<\|[a-zA-Z0-9_]+\|>", "", stream.result.text).strip()

    def warm_vad(self) -> None:
        if self.vad_detector is not None:
            return
        model = VAD.verify(self.model_root)
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.sample_rate = SAMPLE_RATE
        config.num_threads = 1
        config.provider = "cpu"
        self.vad_detector = sherpa_onnx.VoiceActivityDetector(
            config, buffer_size_in_seconds=MAX_AUDIO_SECONDS + 1
        )
        self.vad_config = config

    def speech_regions(self, samples) -> list[tuple[int, int]]:
        self.warm_vad()
        detector = self.vad_detector
        detector.reset()
        window = self.vad_config.silero_vad.window_size
        for offset in range(0, len(samples), window):
            detector.accept_waveform(samples[offset : offset + window])
        detector.flush()
        regions = []
        while not detector.empty():
            segment = detector.front
            start = int(segment.start)
            end = min(len(samples), start + len(segment.samples))
            if 0 <= start < end:
                regions.append((start, end))
            detector.pop()
        return regions

    def warm_ocr(self) -> None:
        if self.ocr_engine is not None:
            return
        paths = {
            stage: spec.verify(self.model_root)
            for stage, spec in (("Det", DET), ("Rec", REC), ("Cls", CLS))
        }
        from rapidocr import RapidOCR

        config = {f"{stage}.model_path": str(path) for stage, path in paths.items()}
        config["Global.log_level"] = "critical"
        config["EngineConfig.onnxruntime.intra_op_num_threads"] = 1
        config["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
        self.ocr_engine = RapidOCR(params=config)

    def recognize_image(self, image) -> list[str]:
        if (
            image.ndim != 3
            or image.shape[2] != 3
            or not 0 < image.shape[0] * image.shape[1] <= MAX_IMAGE_PIXELS
            or image.dtype.name != "uint8"
        ):
            raise ValueError("Expected bounded uint8 BGR image")
        self.warm_ocr()
        result = self.ocr_engine(image)
        return list(result.txts or ())


def make_transcriber(model_root: Path, artifact_root: Path, video_id: str):
    """Use only the fixed audio slot in a private task directory owned by Core."""
    engine = CpuInference(model_root)

    def transcribe(params):
        from blake3 import blake3

        expected = params.audio
        if (
            expected.artifact_path != "audio/input.wav"
            or not 0 < expected.size_bytes <= MAX_WAV_BYTES
        ):
            raise ValueError("Invalid audio reference")
        audio_path = artifact_root / "audio" / "input.wav"
        try:
            with audio_path.open("rb") as audio:
                if not stat.S_ISREG(os.fstat(audio.fileno()).st_mode):
                    raise ValueError
                payload = audio.read(expected.size_bytes + 1)
            if (
                len(payload) != expected.size_bytes
                or blake3(payload).hexdigest() != expected.content_hash
            ):
                raise ValueError
            samples = read_pcm(payload)
        except (OSError, ValueError):
            raise ValueError("Invalid audio reference") from None
        duration = len(samples) * 1000 // SAMPLE_RATE
        segments = []
        for start, end in engine.speech_regions(samples):
            start_ms = start * 1000 // SAMPLE_RATE
            end_ms = min(duration, (end * 1000 + SAMPLE_RATE - 1) // SAMPLE_RATE)
            if end_ms <= start_ms:
                continue
            text = engine.transcribe(samples[start:end], params.language)
            if text:
                segments.append(
                    {
                        "evidence_id": f"asr_{len(segments)}",
                        "start_ms": start_ms,
                        "end_ms": end_ms,
                        "text": text,
                        "origin": "asr",
                        "confidence": None,
                    }
                )
        return {"video_id": video_id, "segments": segments}

    return transcribe
