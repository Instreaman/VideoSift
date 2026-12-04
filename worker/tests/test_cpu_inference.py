import hashlib
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

CPU = Path(__file__).resolve().parents[1] / "cpu_inference.py"
ModelFile = runpy.run_path(str(CPU))["ModelFile"]


def test_pipeline_frames_share_one_engine_and_emit_ordered_records(
    tmp_path, monkeypatch, capsysbinary
):
    entry = runpy.run_path(str(CPU.with_name("pipeline_ocr.py")))["main"]
    factory = Mock()
    monkeypatch.setattr(runpy, "run_path", lambda _: {"CpuInference": factory})
    observed = []

    def recognize(engine, file, mode):
        observed.append((engine, file.name, mode))
        return b"[]" if file.name == "first" else b'["board"]'

    monkeypatch.setitem(entry.__globals__, "recognize", recognize)
    entry(["--batch", str(tmp_path), "deep", "first", "second"])
    factory.assert_called_once_with(tmp_path)
    assert observed == [(factory.return_value, name, "deep") for name in ("first", "second")]
    assert capsysbinary.readouterr().out == b'[0,[]]\n[1,["board"]]\n'


def test_model_identity_rejects_same_size_substitute(tmp_path):
    original = b"token 0\n"
    path = tmp_path / "tokens.txt"
    path.write_bytes(original)
    digest = hashlib.sha1(b"blob 8\0" + original, usedforsecurity=False).hexdigest()
    model = ModelFile(path.name, digest, 8, True)
    assert model.verify(tmp_path) == path
    path.write_bytes(b"token 1\n")
    with pytest.raises(ValueError, match="mismatched model artifact"):
        model.verify(tmp_path)


def test_oversized_or_missing_model_is_rejected_without_leaking_path(tmp_path):
    spec = ModelFile("sample.onnx", hashlib.sha256(b"xyz").hexdigest(), 3)
    path = tmp_path / spec.name
    for contents in (None, b"xyz!"):
        if contents is not None:
            path.write_bytes(contents)
        with pytest.raises(ValueError) as failure:
            spec.verify(tmp_path)
        assert str(failure.value) == "Unavailable or mismatched model artifact: sample.onnx"


def test_asr_reuses_loaded_session_and_can_reload_after_release(tmp_path, monkeypatch):
    namespace = runpy.run_path(str(CPU))
    engine = namespace["CpuInference"](tmp_path)
    setup = engine.warm_asr.__func__.__globals__
    calls = []

    def load(**kwargs):
        calls.append(kwargs)
        return object()

    monkeypatch.setitem(
        sys.modules,
        "sherpa_onnx",
        SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_sense_voice=load)),
    )
    for key in ("ASR", "TOKENS"):
        monkeypatch.setitem(setup, key, SimpleNamespace(verify=lambda root: root / "verified"))

    engine.warm_asr()
    instance = engine.recognizer
    engine.warm_asr()
    assert engine.recognizer is instance
    assert len(calls) == 1
    engine.release()
    assert engine.recognizer is None
    engine.warm_asr()
    assert engine.recognizer is not instance
    assert len(calls) == 2
