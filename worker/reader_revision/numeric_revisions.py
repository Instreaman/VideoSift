"""Corroborate R12/R13 numeric revisions against original ordered speech and subtitles."""

import re
from bisect import bisect_left

from . import numeric_affine, numeric_conditions, numeric_coordinates, numeric_operations

NUMBER = {
    k: str(i)
    for i, k in enumerate(
        (
            "zero one two three four five six seven eight nine ten eleven twelve "
            "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
        ).split()
    )
}


def norm(text):
    s = text.lower().replace("−", " minus ").replace("²", " squared ").replace("³", " cubed ")
    s = re.sub(r"([a-z])\s*_\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", r"\1 sub \2 indexseparator \3", s)
    s = re.sub(r"([a-z])\s*\bsub\s+(\d+)\s*,\s*(\d+)", r"\1 sub \2 indexseparator \3", s)
    s = re.sub(r"([a-z])\s*_\s*(\d+)", r"\1 sub \2", s)
    # Parentheses around an individual scalar factor do not alter its value.
    # All other grouping survives tokenization and needs corresponding acoustic evidence.
    s = re.sub(r"\(\s*([a-z](?:\s+sub\s+\d+(?:\s+indexseparator\s+\d+)?)?)\s*\)", r" \1 ", s)
    s = re.sub(r"(?<=\d),(?=\d)", " numberseparator ", s)
    s = re.sub(r"(?<=\d):(?=\d)", " ratio ", s)
    s = re.sub(r"(?<=\d)!(?=\s*(?:[+*/=.)-]|$))", " factorial ", s)
    s = re.sub(r"\b([a-z])!(?=\s*(?:[+*/=.)-]|$))", r"\1 factorial ", s)
    s = re.sub(r"(?<![\w.])\.(?=\d)", "0.", s)
    s = re.sub(r"\b(?:equals|equalling)\b", "equal", s)
    translate = str.maketrans(
        {
            "=": " equal ",
            "+": " plus ",
            "×": " times ",
            "*": " times ",
            "/": " divided by ",
            "<": " less than ",
            ">": " greater than ",
            "-": " minus ",
            "^": " raised to ",
            "≤": " less than or equal ",
            "≥": " greater than or equal ",
            "≠": " not equal ",
            "±": " plus or minus ",
        }
    )
    terms = re.findall(
        r"[^\W\d_]+(?:'[^\W\d_]+)?|\d+(?:\.\d+)?|_|[^\w\s.,?!:;]", s.translate(translate)
    )
    return [NUMBER.get(t, t) for t in terms]


class Audio:
    def __init__(self, ws):
        self.ws = ws
        self.t = [v[1] for v in ws]

    def exact(self, text, lo, hi):
        start = max(0, bisect_left(self.t, lo - 1300) - 1)
        stop = bisect_left(self.t, hi + 1300)
        phrase = norm(text)
        seq = []
        idx = []
        for i in range(start, stop):
            part = norm(self.ws[i][0])
            seq.extend(part)
            idx.extend([i] * len(part))
        pos = [i for i in range(len(seq) - len(phrase) + 1) if seq[i : i + len(phrase)] == phrase]
        if len(pos) != 1:
            return
        a = idx[pos[0]]
        b = idx[pos[0] + len(phrase) - 1]
        return a, b, self.ws[a][1], self.ws[b][2]


def proposals(stage, rows, pool, units, words, alternate, cues, forbidden):
    def safe(u):
        return not any(start < u["end_ms"] and u["start_ms"] < end for start, end in forbidden)

    source = sorted((u for u in units if u.get("proof") and safe(u)), key=lambda v: v["start_ms"])
    voices = (Audio(words), Audio(alternate))
    cards = [
        dict(
            knowledge_item_id=c["knowledge_item_id"],
            text=c["body"],
            _sources=[pool.rows[pool.resolve(eid)] for eid in c["evidence_ids"]],
        )
        for c in rows
    ]
    if stage == 12:
        offers = numeric_operations.events(source, cards, voices)
    elif stage == 13:
        offers, equations = numeric_affine.events(source, cards, voices)
        offers += numeric_coordinates.point_events(source, cards, voices, cues)
        offers += numeric_coordinates.map_events(source, cards, voices, equations)
        offers += numeric_conditions.events(source, cards, voices, cues)
    else:
        raise ValueError("Unsupported numeric revision")
    return [q for q in offers if all(safe(u) for u in q["units"])]
