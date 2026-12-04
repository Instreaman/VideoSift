"""Confirm uncertain subtitle timings against locally re-decoded audio."""

import re

from .clock import timed_words
from .spoken_numbers import atoms

LEX = re.compile(r"(?<!\w)[+-]?\d+(?:\.\d+)?(?:/\d+)?%?|[a-z]+(?:'[a-z]+)*|[/^%²³×*=+−]")

FILLERS = {"the", "uh", "um"}
EXPAND = {
    "we're": "we are",
    "they're": "they are",
    "you're": "you are",
    "it's": "it is",
    "we'll": "we will",
    "i'll": "i will",
    "we've": "we have",
    "you've": "you have",
    "doesn't": "does not",
    "isn't": "is not",
    "don't": "do not",
    "can't": "cannot",
    "didn't": "did not",
    "wasn't": "was not",
    "aren't": "are not",
    "won't": "will not",
}


def canon(word: str) -> str:
    symbols = {
        "/": "per",
        "^": "power",
        "%": "percent",
        "²": "squared",
        "³": "cubed",
        "×": "times",
        "*": "times",
        "=": "equals",
        "+": "plus",
        "−": "minus",
    }
    if word in symbols:
        return symbols[word]
    return "" if word in FILLERS else EXPAND.get(word, word).replace(" ", "").replace("'", "")


def equivalent_spans(q: list[str], spoken: list[list]) -> list[tuple[int, int]]:
    needle = "".join(canon(atom) for atom, _, _ in atoms(q))
    chars, at, until = "", [], []
    edges = {0}
    for atom, i, j in atoms([w[0] for w in spoken]):
        s = canon(atom)
        chars += s
        at.extend([i] * len(s))
        until.extend([j] * len(s))
        edges.add(len(chars))
    if not needle:
        return []
    spans = []
    for m in re.finditer(re.escape(needle), chars):
        if m.start() in edges and m.end() in edges:
            spans.append((spoken[at[m.start()]][1], spoken[until[m.end() - 1]][2]))
    return spans


def anchor_bounds(rows: list[dict], i: int) -> tuple[int, int]:
    # The closest unaltered left/right speech anchors bound a credible local relocation.
    left = next((r for r in reversed(rows[:i]) if r["status"] == "supported"), None)
    right = next((r for r in rows[i + 1 :] if r["status"] == "supported"), None)
    return (left["end_ms"] - 900 if left else 0, right["start_ms"] + 900 if right else 2**53)


def in_sequence(start: int, end: int, bounds: tuple[int, int]) -> bool:
    return start >= bounds[0] and end <= bounds[1]


def within_cue(start: int, end: int, lo: int, hi: int) -> bool:
    duration = hi - lo
    return (
        start >= lo - 800
        and end <= hi + 800
        and abs((start + end - lo - hi) / 2) <= max(1100, duration * 0.22)
    )


def confirm_clock(original_rows, vtt, duration, decode):
    cache = {}
    rows = [dict(r) for r in original_rows]
    recovered = rejected = 0
    for i, (row, cue) in enumerate(zip(rows, vtt, strict=True)):
        bounds = anchor_bounds(original_rows, i)
        row["initial_status"] = row["status"]
        invalid = row["status"] == "retimed" and not in_sequence(
            row["start_ms"], row["end_ms"], bounds
        )
        if invalid:
            row["rejected_candidate_ms"] = [row["start_ms"], row["end_ms"]]
            row.update(
                status="unverified",
                reason="retiming_crosses_neighboring_audio_anchors",
                start_ms=cue["start_ms"],
                end_ms=cue["end_ms"],
            )
            rejected += 1
        if row["status"] != "unverified":
            continue
        row["initial_asr"] = {
            "start_ms": row.pop("asr_start_ms", None),
            "end_ms": row.pop("asr_end_ms", None),
            "windows_ms": row["asr_windows_ms"],
            "matched_words": row["matched_words"],
        }
        row["asr_windows_ms"] = []
        row["matched_words"] = 0
        lo, hi = cue["start_ms"], cue["end_ms"]
        a, b = max(0, lo - 2200), min(duration, hi + 2200)
        if b <= a or b - a > 60000:
            row["local_asr"] = {
                "start_ms": a,
                "end_ms": b,
                "text": "",
                "reason": "window_unavailable",
            }
            continue
        name = f"{a}_{b}"
        if name not in cache:
            result = decode(a, b)
            cache[name] = {
                "text": result.text,
                "words": timed_words(result, a, b, pattern=LEX),
            }
        spoken = cache[name]["words"]
        trace = {"start_ms": a, "end_ms": b, "text": cache[name]["text"]}
        row["local_asr"] = trace
        row["asr_windows_ms"] = [[a, b]]
        spans = equivalent_spans(LEX.findall(cue["text"].lower().replace("’", "'")), spoken)
        candidates = [(s, e) for s, e in spans if within_cue(s, e, lo, hi)]
        if len(candidates) != 1:
            trace["reason"] = "exact_ordered_content_not_unique_at_cue"
            continue
        s, e = candidates[0]
        if not in_sequence(s, e, bounds):
            trace["reason"] = "match_crosses_neighboring_audio_anchors"
            continue
        if sum(bool(canon(w)) for w in cue["words"]) < 3 and (s < lo or e > hi):
            trace["reason"] = "short_match_outside_original_window"
            continue
        # Do not admit a nominally long cue compressed into a tiny interval.
        if len(cue["words"]) * 1000 > 8 * (hi - lo):
            trace["reason"] = "implausible_caption_rate"
            continue
        trace.update(matched_start_ms=s, matched_end_ms=e, reason="matching_local_audio")
        row.update(
            status="supported",
            reason="second_decode_equivalent_ordered_content",
            start_ms=lo,
            end_ms=hi,
            asr_start_ms=s,
            asr_end_ms=e,
            matched_words=row["total_words"],
        )
        if row["initial_status"] == "unverified":
            recovered += 1
    return rows, cache
