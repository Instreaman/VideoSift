"""Bind a worker-approved caption excerpt to its original bytes and both ASR clocks."""

import re
from bisect import bisect_left

NUMBER = {
    w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())
}


def canonical(text):
    """Check literal speech spelling; upstream arithmetic disambiguates tuple digits."""
    text = re.sub(r"\b([0-9])['’]s\b", r"\1", text.lower())
    text = re.sub(r"\b(?:zeros|zeroes)\b", "0", text)
    text = re.sub(r"[-−]\s*(?=\d)", " minus ", text)
    if re.search(r"[^a-z0-9\s.,?!;:'’()\-]", text):
        return None
    return "".join(NUMBER.get(w, w) for w in re.findall(r"[a-z]+|[0-9]+", text))


def _clock_range(voice, u, target):
    lo = bisect_left(voice.t, u["start_ms"] - 650)
    hi = bisect_left(voice.t, u["end_ms"] + 651)
    hits = []
    for a in range(lo, hi):
        if abs(voice.ws[a][1] - u["start_ms"]) > 650:
            break
        for b in range(a, hi):
            if abs(voice.ws[b][2] - u["end_ms"]) <= 650:
                if canonical(" ".join(w[0] for w in voice.ws[a : b + 1])) == target:
                    hits.append((a, b))
    return hits[0] if len(hits) == 1 else None


def bind_excerpt(u, cues, voices):
    target = canonical(u["text"])
    if not target or len(u["text"].encode()) > 8192:
        return None
    clocks = [_clock_range(v, u, target) for v in voices]
    if not all(clocks):
        return None
    a, b = clocks[0]
    c, d = clocks[1]
    if (
        max(
            abs(voices[0].ws[a][1] - voices[1].ws[c][1]),
            abs(voices[0].ws[b][2] - voices[1].ws[d][2]),
        )
        > 650
    ):
        return None
    lo, hi = u.get("cue_interval_ms", [u["start_ms"] - 1500, u["end_ms"] + 1500])
    opts = []
    needle = u["text"].encode()
    for i, q in enumerate(cues):
        if q["end_ms"] < lo or q["start_ms"] > hi:
            continue
        for j in range(i, min(i + 8, len(cues))):
            if j > i and cues[j]["start_ms"] - cues[j - 1]["end_ms"] > 650:
                break
            if cues[j]["start_ms"] > hi:
                break
            blob = " ".join(cue["text"].strip() for cue in cues[i : j + 1]).encode()
            idx = blob.find(needle)
            if idx < 0 or blob.find(needle, idx + 1) != -1:
                continue
            if idx >= len(q["text"].strip().encode()) or idx + len(needle) <= len(blob) - len(
                cues[j]["text"].strip().encode()
            ):
                continue
            opts.append((i, j, idx, idx + len(needle)))
    if len(opts) != 1:
        return None
    first, last, start, end = opts[0]
    return dict(
        kind="subtitle_excerpt",
        first_cue=first,
        last_cue=last,
        start_byte=start,
        end_byte=end,
        first_word=a,
        last_word=b,
        alternate_first=c,
        alternate_last=d,
        start_ms=u["start_ms"],
        end_ms=u["end_ms"],
    )


def retimed_definition(index, u, voices):
    from .numeric_operations import content

    full = [_clock_range(voice, u, canonical(u["text"])) for voice in voices]
    parsed = content(u["text"])
    if not parsed:
        raise ValueError("Missing operand definition")
    match = parsed[1]
    decisive = (match[1] + " " + match[2]).lower() if match[1] else match["op"].lower() + " of"
    hits = [v.exact(decisive, u["start_ms"] - 2200, u["end_ms"]) for v in voices]
    if not all(hits):
        raise ValueError("Both operand clocks are required")
    for i, r in enumerate(full):
        if r and voices[i].ws[r[0]][1] == u["start_ms"]:
            return dict(
                kind="retimed_unit",
                index=index,
                alternate=bool(i),
                first=r[0],
                last=r[1],
                first_word=hits[0][0],
                last_word=hits[0][1],
                alternate_first=hits[1][0],
                alternate_last=hits[1][1],
            )
    raise ValueError("The complete original definition is unavailable")


_INDEX = r"([a-z])(?:\s+sub\s+([0-9])\s*,\s*([0-9])|\s*_\s*\(\s*([0-9])\s*,\s*([0-9])\s*\))"
_INDEX_TOKEN = re.compile(r"\(\s*" + _INDEX + r"\s*\)|" + _INDEX, re.I | re.ASCII)


def compact_caption_literal(text):
    stripped = text.strip()
    if not stripped.endswith(".") or not stripped.isascii():
        return None

    def replace(match):
        captures = match.groups()
        name, a, b, c, d = captures[:5] if captures[0] else captures[5:]
        return f" {name} sub {a or c}{b or d} "

    value, changed = _INDEX_TOKEN.subn(replace, stripped[:-1].lower())
    if not changed or re.search(r"[^a-z0-9\s]", value):
        return None
    return " ".join(NUMBER.get(q, q) for q in re.findall(r"[a-z]+|\d+", value)) + "."


def compact_index_proof(u, cues, voices):
    text = u["author_notation"]
    if compact_caption_literal(text) != u["text"]:
        return None
    i, j = u["official_start"] - 1, u["official_end"] - 1
    if not 0 <= i <= j < min(len(cues), i + 3):
        return None
    joined = " ".join(c["text"].strip() for c in cues[i : j + 1]).encode()
    needle = text.encode()
    begin = joined.rfind(needle)
    if begin < 0 or joined.find(needle) != begin or begin + len(needle) != len(joined):
        return None
    a, b = u["word_first"], u["word_last"]
    t = u["start_ms"]
    e = u["end_ms"]
    voice = voices[1]
    h = voice.exact(u["text"], t, e)
    if not h:
        return None
    c, d, s, f = h
    if max(abs(s - t), abs(e - f)) > 1700:
        return None
    return dict(
        kind="compact_index_caption",
        first_cue=i,
        last_cue=j,
        start_byte=begin,
        end_byte=len(joined),
        first_word=a,
        last_word=b,
        alternate_first=c,
        alternate_last=d,
        start_ms=t,
        end_ms=e,
    )
