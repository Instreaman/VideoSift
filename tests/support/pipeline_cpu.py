"""Deterministic acoustic backend for the real supervised Worker transport."""

import wave


def make_transcriber(model_root, artifact_root, video_id):
    def transcribe(params):
        path = artifact_root / "audio" / "input.wav"
        if params.audio.size_bytes != path.stat().st_size:
            raise ValueError("Unexpected WAV length")
        with wave.open(str(path)) as audio:
            assert audio.getframerate() == 16000
            assert audio.getnchannels() == 1
            assert any(audio.readframes(16000))
        return {
            "video_id": video_id,
            "segments": [
                {
                    "evidence_id": "speech",
                    "start_ms": 0,
                    "end_ms": 500,
                    "text": "Synthetic audio observation",
                    "confidence": None,
                    "origin": "asr",
                }
            ],
        }

    return transcribe
