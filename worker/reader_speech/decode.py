"""CPU inference for source speech and captions in core's private media staging directory."""

from cpu_inference import ASR, TOKENS, CpuInference

from .authored import arithmetic_rows
from .clock import align_clock, parse_vtt, timed_words
from .confirm import confirm_clock
from .gaps import MARK


class AudioPasses:
    def __init__(self, samples, model_root):
        self.samples = samples
        self.duration = len(samples) // 16
        self.engine = CpuInference(model_root)
        self.model_root = model_root
        self.window_decoders = {}

    def release(self):
        self.engine.release()
        self.window_decoders.clear()

    def decode(self, begin, end, itn=None):
        import numpy as np

        if not 0 <= begin < end <= self.duration or end - begin > 60_000:
            raise ValueError("Invalid acoustic window")
        if itn is None:
            self.engine.warm_asr("en")
            decoder = self.engine.recognizer
        else:
            if itn not in self.window_decoders:
                import sherpa_onnx

                self.window_decoders[itn] = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(ASR.verify(self.model_root)),
                    tokens=str(TOKENS.verify(self.model_root)),
                    provider="cpu",
                    language="en",
                    num_threads=2,
                    use_itn=itn,
                )
            decoder = self.window_decoders[itn]
        audio = self.samples[16 * begin : 16 * end].astype(np.float32) / 32768.0
        stream = decoder.create_stream()
        stream.accept_waveform(16000, audio)
        decoder.decode_stream(stream)
        return stream.result

    def speech_pass(self, first_ms, following_ms):
        import numpy as np

        self.engine.warm_asr("en")
        words = []
        # The final partial block includes all source samples, even a fractional millisecond.
        start = 0
        while start < len(self.samples):
            stop = min(len(self.samples), start + 16 * (first_ms if start == 0 else following_ms))
            if stop - start >= 2400:
                stream = self.engine.recognizer.create_stream()
                stream.accept_waveform(16000, self.samples[start:stop].astype(np.float32) / 32768.0)
                self.engine.recognizer.decode_stream(stream)
                words.extend(timed_words(stream.result, start // 16, stop // 16))
            start = stop
        if not words:
            raise ValueError("Source has no recognized timed words")
        return words

    def evidence(self, begin, end, itn):
        result = self.decode(begin, end, itn)
        return dict(
            start_ms=begin,
            end_ms=end,
            use_itn=itn,
            text=result.text,
            tokens=result.tokens,
            times_ms=[begin + round(t * 1000) for t in result.timestamps],
        )

    def acoustic_windows(self, rows):
        primary = {}
        alternate = {}
        for row in rows:
            a, b = row["start_ms"], row["end_ms"]
            key = f"{a}-{b}"
            if key in primary:
                continue
            primary[key] = []
            if b - a > 40000:
                continue
            for pad, itn in ((1200, False), (2500, True)):
                lo, hi = max(0, a - pad), min(self.duration, b + pad)
                if hi > lo:
                    primary[key].append(self.evidence(lo, hi, itn))
            lo, hi = max(0, a - 3600), min(self.duration, b + 3400)
            if hi > lo:
                alternate[key] = self.evidence(lo, hi, True)
        return dict(candidates=rows, windows=primary), dict(windows=alternate)

    def contrast(self, units, words):
        covered = {i for u in units for i in range(u["word_first"], u["word_last"] + 1)}
        gaps = []
        for i, word in enumerate(words):
            if i in covered:
                continue
            if not gaps or gaps[-1]["last_word"] != i - 1 or word[1] - gaps[-1]["end_ms"] > 2000:
                gaps.append(
                    dict(
                        first_word=i,
                        last_word=i,
                        start_ms=word[1],
                        end_ms=word[2],
                        status="unverified",
                    )
                )
            else:
                gaps[-1].update(last_word=i, end_ms=word[2])
        rows = []
        for gap in gaps:
            group = words[gap["first_word"] : gap["last_word"] + 1]
            hit = next((w for w in group if MARK.search(w[0].lower())), None)
            if len(group) < 8 or hit is None:
                continue
            lo = max(gap["start_ms"], hit[1] - 12500)
            hi = min(gap["end_ms"], hit[1] + 17000)
            if hi - lo < 2200:
                continue
            proofs = []
            for pad, itn in ((1550, False), (3550, True)):
                a = max(0, lo - pad)
                b = min(self.duration, hi + pad)
                r = self.decode(a, b, itn)
                proofs.append(
                    dict(
                        clip=[a, b],
                        itn=itn,
                        text=r.text,
                        tokens=r.tokens,
                        times_ms=[a + round(t * 1000) for t in r.timestamps],
                        words=timed_words(r, a, b),
                    )
                )
            rows.append(dict(gap=gap, window=[lo, hi], decodes=proofs))
            if len(rows) == 10:
                break
        return rows


def observe(audio, transcript, external, embedded, duration_ms, screens):
    main = audio.speech_pass(20_000, 20_000)
    alternate = audio.speech_pass(11_000, 27_000)
    captions = parse_vtt(external)
    if len(captions) != len(transcript["segments"]):
        raise ValueError("Inconsistent subtitle clocks")
    initial, same = align_clock(captions, parse_vtt(embedded), main, duration_ms)
    aligned, local = confirm_clock(initial, captions, audio.duration, audio.decode)
    rows = arithmetic_rows(external, embedded, transcript["segments"])
    acoustic, other = audio.acoustic_windows(rows)
    return dict(
        words=main,
        alternate_words=alternate,
        alignment=aligned,
        embedded=same,
        local_windows=local,
        acoustic_windows=acoustic,
        alternate_windows=other,
        screens=screens,
    )
