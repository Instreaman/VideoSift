"""Identify arithmetic authored both in external subtitles and in the original embedded track."""

import html
import re
from collections import Counter

from .matching import sentences

STAMP = r"(?:\d+:)?\d{2}:\d{2}[.,]\d{3}"
INTERVAL = re.compile(rf"({STAMP})\s*-->\s*({STAMP})")
NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
FRACTION = re.compile(rf"(?<![\w.]){NUM}\s*/\s*{NUM}(?!\w|\.\d)")
ATOM = rf"(?:[a-zA-ZΑ-ω]{{1,15}}\([^()\n]{{1,28}}\)|[a-zA-ZΑ-ω]{{1,3}}(?:_\w+)?|{NUM})"
EXPR = rf"{ATOM}(?:\s*[+*/^×÷−-]\s*{ATOM})*"
EQUALITY = re.compile(rf"(?<![\w.]){EXPR}\s*(?:=|≠|≈|≤|≥|<|>)\s*{EXPR}(?!\w|\.\d)")
RUN = re.compile(r"(?<![\w.])[\d.()+*/−^×÷=+-]+(?:[ \t]+[\d.()+*/−^×÷=+-]+)*(?![\w.])")
OP = re.compile(r"(?<=[\d)])\s*(?:[+*/^×÷=−-])\s*(?=[(.\d])")
NUMERIC_LANGUAGE = re.compile(
    r"\b(?:times|divided by|multipl(?:y|ied)|plus|minus|over|square "
    r"root of|equal(?:s| to)|works out to|add(?:s)? up to)\b",
    re.I,
)
COUNT = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|half|quarter|third)\b", re.I
)
BOUNDARY = re.compile(r"(?<=[.!?])\s+|\s+\*\s+(?=[A-Z\[])")


def ms(value):
    h, m, s = ("0:" + value if value.count(":") == 1 else value).replace(",", ".").split(":")
    return (int(h) * 3600 + int(m) * 60) * 1000 + round(float(s) * 1000)


def parse(text):
    output = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").lstrip("\ufeff")):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            t = INTERVAL.search(line)
            if t:
                raw = " ".join(lines[i + 1 :])
                # Remove only valid VTT inline spans. Preserve numeric '<' and all math.
                raw = re.sub(
                    r"</?(?:c(?:\.[\w-]+)*|i|b|u|ruby|rt|v(?: [^>]+)?|lang(?: [^>]+)?)>", "", raw
                )
                normalized = " ".join(html.unescape(raw).split())
                if normalized:
                    output.append((ms(t[1]), ms(t[2]), normalized))
                break
    return output


def arithmetic(sentence):
    hits = []
    for pat, label in [(EQUALITY, "symbolic_relation"), (FRACTION, "literal_ratio")]:
        for m in pat.finditer(sentence):
            hits.append((label, m.group().strip(), m.start(), m.end()))
    for m in RUN.finditer(sentence):
        original = m.group().strip().rstrip(".,")
        if not re.search(r"\d", original) or not OP.search(original):
            continue
        if not any(ch in original for ch in "+*^×÷=−-()"):
            continue
        # A trailing parenthesis is meaningful; store the exact substring.
        hits.append(("numeric_arithmetic", original, m.start(), m.start() + len(original)))
    spoken = [
        m
        for m in NUMERIC_LANGUAGE.finditer(sentence)
        if m.group().lower() != "over"
        or re.search(
            r"(?:\b[A-Za-z]|\d|\bone|\btwo|\bthree|\bfour)\s*$", sentence[: m.start()], re.I
        )
    ]
    if spoken and COUNT.search(sentence):
        hits.extend(("arithmetic_words", m.group(), m.start(), m.end()) for m in spoken)
    return sorted(set(hits), key=lambda g: (g[2], g[3], g[0]))


def arithmetic_rows(external, embedded, cues):
    w = parse(external)
    e = parse(embedded)
    ec = Counter(e)
    rows = []
    runs = []
    run = []
    for i, cue in enumerate(w, 1):
        if ec[cue] > 0:
            ec[cue] -= 1
            run.append((i, *cue))
        else:
            if run:
                runs.append(run)
                run = []
    if run:
        runs.append(run)
    for run in runs:
        text = ""
        spans = []
        for n, a, b, line in run:
            if text:
                text += " "
            start = len(text)
            text += line
            spans.append((start, len(text), n, a, b, line))
        positions = list(BOUNDARY.finditer(text))
        slices = list(
            zip(
                [0] + [m.end() for m in positions],
                [m.start() for m in positions] + [len(text)],
                strict=False,
            )
        )
        for a, b in slices:
            sentence = text[a:b].strip()
            if not sentence:
                continue
            # Never label the truncated end of a matched run a complete sentence.
            if b == len(text) and sentence[-1] not in ".!?":
                continue
            if a == 0 and run[0][0] != 1 and not sentence[0].isupper():
                continue
            matches = arithmetic(sentence)
            if not matches:
                continue
            c = [q for q in spans if q[0] < a + len(sentence) and q[1] > a]
            pieces = []
            for kind, literal, start, end in matches:
                q = [s for s in c if s[0] < a + end and s[1] > a + start]
                pieces.append(
                    {
                        "kind": kind,
                        "literal": literal,
                        "cue_ids": [s[2] for s in q],
                        "start_ms": q[0][3],
                        "end_ms": q[-1][4],
                    }
                )
            rows.append(
                {
                    "sentence": sentence,
                    "start_ms": c[0][3],
                    "end_ms": c[-1][4],
                    "cues": [
                        {"id": s[2], "start_ms": s[3], "end_ms": s[4], "text": s[5]} for s in c
                    ],
                    "matches": pieces,
                    "support": (
                        "exact_in_embedded_track_and_official_webvtt; one shared caption "
                        "source; audio/visual support unverified"
                    ),
                }
            )
    rows = [
        dict(
            text=r["sentence"],
            first_cue=r["cues"][0]["id"],
            last_cue=r["cues"][-1]["id"],
            start_ms=r["start_ms"],
            end_ms=r["end_ms"],
            source="official_arithmetic",
        )
        for r in rows
    ]
    known = {r["text"] for r in rows}
    cue_values = w
    emb = Counter(e)
    if len(cues) != len(cue_values):
        raise ValueError("Caption index differs")
    for t, lo, hi in sentences(cues):
        if t in known or not re.search(
            r"\b(?:squared|cubed|power of|to the power|square root|cube root)\b", t, re.I
        ):
            continue
        if any(emb[c] == 0 for c in cue_values[lo : hi + 1]):
            continue
        rows.append(
            dict(
                text=t,
                first_cue=lo + 1,
                last_cue=hi + 1,
                start_ms=cues[lo]["start_ms"],
                end_ms=cues[hi]["end_ms"],
                source="matching_authored_power_words",
            )
        )
    return rows
