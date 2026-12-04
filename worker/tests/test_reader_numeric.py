import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

bind_excerpt = importlib.import_module("reader_revision.numeric_excerpt").bind_excerpt
Audio = importlib.import_module("reader_revision.numeric_revisions").Audio


def clock(texts):
    return Audio([(w, 100 + i * 250, 320 + i * 250) for i, w in enumerate(texts)])


def test_caption_excerpt_binds_exact_utf8_range_and_two_distinct_word_streams():
    cues = [
        {"start_ms": 0, "end_ms": 650, "text": "Earlier — the count"},
        {"start_ms": 650, "end_ms": 1000, "text": "is two."},
    ]
    unit = {"start_ms": 100, "end_ms": 1070, "text": "the count is two."}
    first = clock(["the", "count", "is", "two"])
    second = clock(["the", "count", "is", "2"])
    part = bind_excerpt(unit, cues, [first, second])
    assert part["first_cue"] == 0 and part["last_cue"] == 1
    raw = " ".join(c["text"] for c in cues).encode()
    assert raw[part["start_byte"] : part["end_byte"]].decode() == unit["text"]
    assert bind_excerpt(unit, cues, [first, clock(["the", "count", "is", "three"])]) is None
    assert bind_excerpt(dict(unit, text="the count is zero."), cues, [first, second]) is None
