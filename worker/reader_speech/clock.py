"""Bind external subtitles to English timed words on the original clock."""

import re
from bisect import bisect_right
from collections import defaultdict
from difflib import SequenceMatcher
from html import unescape
from itertools import pairwise

WORD = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")
TIMING = re.compile(r"([\d:.]+)\s+-->\s+([\d:.]+)")


def tokens(text: str) -> list[str]:
    text = unescape(re.sub(r"<[^>]+>", " ", text)).lower()
    return WORD.findall(text.replace("’", "'"))


def milliseconds(text: str) -> int:
    parts = text.split(":")
    elapsed = 0.0
    for part in parts:
        elapsed = 60 * elapsed + float(part)
    return round(elapsed * 1000)


def parse_vtt(raw: str) -> list[dict]:
    lines = raw.splitlines()
    cues = []
    for i, line in enumerate(lines):
        m = TIMING.fullmatch(line.strip())
        if not m:
            continue
        content = []
        for text in lines[i + 1 :]:
            if not text.strip():
                break
            content.append(text.strip())
        cues.append(
            {
                "start_ms": milliseconds(m[1]),
                "end_ms": milliseconds(m[2]),
                "text": " ".join(content),
                "words": tokens(" ".join(content)),
            }
        )
    return cues


def timed_words(result, start: int, stop: int, *, pattern=WORD) -> list[list]:
    pieces, times = result.tokens, result.timestamps
    if not pieces or len(pieces) != len(times):
        return []
    text = "".join(pieces).lower().replace("’", "'")
    edges = []
    offset = 0
    for p in pieces:
        offset += len(p)
        edges.append(offset)
    words = []
    for matched in pattern.finditer(text):
        first = bisect_right(edges, matched.start())
        last = bisect_right(edges, matched.end() - 1)
        begin = min(stop - 1, start + round(times[first] * 1000))
        last_emission = start + round(times[last] * 1000)
        next_emission = start + round(times[last + 1] * 1000) if last + 1 < len(times) else stop
        end = min(stop, max(begin + 1, min(next_emission, last_emission + 420)))
        words.append([matched[0], begin, end, start])
    return words


MEANING_WORDS = set(
    "no not never without except before after less more greater lower higher left right up down "
    "increase increases decrease decreases positive negative zero one two three four five six "
    "seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred "
    "thousand million".split()
)


def significant(word: str) -> bool:
    return word in MEANING_WORDS or word.endswith("n't") or any(c.isdigit() for c in word)


def matching_pairs(a: list[str], b: list[str], offset: int = 0) -> list[tuple[int, int]]:
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return [(i + k, j + offset + k) for i, j, size in blocks for k in range(size)]


def anchored_match(q: list[str], speech: list[list], pairs: list[tuple[int, int]]) -> dict | None:
    if not pairs:
        return None
    begin, end = pairs[0][1], pairs[-1][1]
    matched = len(pairs)
    span = end - begin + 1
    qi, ai = {i for i, j in pairs}, {j for i, j in pairs}
    protected = any(significant(w) for i, w in enumerate(q) if i not in qi) or any(
        significant(speech[j][0]) for j in range(begin, end + 1) if j not in ai
    )
    return {
        "left": begin,
        "right": end,
        "matched": matched,
        "span": span,
        "coverage": matched / len(q),
        "precision": matched / span,
        "edge": pairs[0][0] <= 1 and pairs[-1][0] >= len(q) - 2,
        "protected_mismatch": protected,
    }


def assess(cue: dict, speech: list[list], raw: list[str], glob: list, anchors: dict) -> dict:
    q, start, end = cue["words"], cue["start_ms"], cue["end_ms"]
    row = {
        "original_start_ms": start,
        "original_end_ms": end,
        "start_ms": start,
        "end_ms": end,
        "status": "unverified",
        "reason": "no_speech_anchor",
        "matched_words": 0,
        "total_words": len(q),
        "asr_windows_ms": [],
    }
    if not q:
        return row
    matches = {}

    def collect(pairs):
        hit = anchored_match(q, speech, pairs)
        if hit is not None:
            matches[(hit["left"], hit["right"])] = hit

    collect(glob)
    if len(q) >= 3:
        seeds = [(len(anchors[t]), i, t) for i, t in enumerate(pairwise(q)) if t in anchors]
        starts = set()
        for _, i, t in sorted(seeds)[:4]:
            starts.update(j - i for j in anchors[t])
        for pivot in sorted(starts, key=lambda j: abs(speech[max(0, j)][1] - start))[:32]:
            a = max(0, pivot - 3)
            b = min(len(raw), pivot + len(q) + 4)
            collect(matching_pairs(q, raw[a:b], a))
    if not matches:
        return row

    def temporal_error(h):
        left, right = speech[h["left"]][1], speech[h["right"]][2]
        return max(0, start - left, right - end), abs((left + right - start - end) / 2)

    def eligible(h):
        return (
            h["coverage"] >= (1.0 if len(q) < 5 else 0.78)
            and h["precision"] >= 0.74
            and h["edge"]
            and not h["protected_mismatch"]
        )

    def rank(h):
        return (eligible(h), h["matched"] ** 2 / h["span"], -temporal_error(h)[1])

    ranked = sorted(matches.values(), key=rank, reverse=True)
    h = ranked[0]
    a, b = h["left"], h["right"]
    left, right = speech[a][1], speech[b][2]
    overlap, midpoint_error = temporal_error(h)
    blocks = sorted({speech[i][3] for i in range(a, b + 1)})
    row.update(
        matched_words=h["matched"],
        asr_start_ms=left,
        asr_end_ms=right,
        asr_windows_ms=[[t, t + 20000] for t in blocks],
    )
    if not eligible(h):
        row["reason"] = (
            "unconfirmed_meaning_word" if h["protected_mismatch"] else "insufficient_ordered_speech"
        )
        return row
    rate = 1000 * len(q) / max(1, end - start)
    if overlap <= 1000 and midpoint_error <= max(950, 0.20 * (end - start)) and rate <= 8:
        if len(q) < 3 and not glob:
            row["reason"] = "short_without_global_anchor"
        else:
            row.update(status="supported", reason="ordered_speech_at_caption_time")
        return row
    if len(q) < 5 or h["coverage"] < 0.88 or h["precision"] < 0.84:
        row["reason"] = "imprecise_or_short_relocation"
        return row
    for alternative in ranked[1:]:
        if (
            eligible(alternative)
            and alternative["matched"] >= h["matched"] - 1
            and (alternative["right"] < a or alternative["left"] > b)
        ):
            row["reason"] = "ambiguous_repeated_phrase"
            return row
    row.update(
        status="retimed",
        reason="unique_ordered_speech_at_other_time",
        start_ms=max(0, left - 200),
        end_ms=right + 150,
    )
    return row


def align_clock(captions, embedded, speech, duration):
    same_text = sum(x["words"] == y["words"] for x, y in zip(captions, embedded, strict=False))
    same_time = sum(
        abs(x["start_ms"] - y["start_ms"]) <= 1 and abs(x["end_ms"] - y["end_ms"]) <= 1
        for x, y in zip(captions, embedded, strict=False)
    )
    raw = [word[0] for word in speech]
    text = [w for cue in captions for w in cue["words"]]
    mapping = dict(matching_pairs(text, raw))
    anchors = defaultdict(list)
    for i, pair in enumerate(pairwise(raw)):
        anchors[pair].append(i)
    offset = 0
    rows = []
    for i, cue in enumerate(captions, 1):
        width = len(cue["words"])
        glob = [(n, mapping[offset + n]) for n in range(width) if offset + n in mapping]
        rows.append({"index": i, **assess(cue, speech, raw, glob, anchors)})
        offset += width
    for row in rows:
        row["end_ms"] = min(duration, row["end_ms"])
        row["asr_windows_ms"] = [[lo, min(hi, duration)] for lo, hi in row["asr_windows_ms"]]
    return rows, len(captions) == len(embedded) == same_text == same_time
